import pandas as pd
import requests
import sys
import json
import os
import time
import traceback
from io import BytesIO

# =====================================================================
# KÉZI KÉSZLETFRISSÍTÉS (vészmegoldás)
# Akkor használd, ha a fő automatizmus nem tudja letölteni az exportot.
# A kézzel feltöltött exportból dolgozik (ID, SKU, Stock = webshop készlet).
# =====================================================================

NAGYKER_URL = "https://store.dreamlove.es/dyndata/exportaciones/csvzip/catalog_1_51_125_2_8964ad7838ce7787975ab7a21a3787ff_csv_plain.csv?tkn=cafec080b46f4deef3b89a9875c33c3ff0d99ddb8e302a9461acc0eab27d7973"

# A kézzel feltöltött export (ID, SKU, Stock)
KEZI_EXPORT_FILE = "Products-Export-SKU-ID-STOCK-for-Github-MANUALIS.csv"

# Ide kerülnek a változások, ezt olvassa a kézi import a WordPressben
KEZI_SURGOS_FILE = "surgos_frissites_valtoztak-MANUALIS.csv"

# A fő script "emlékezete": ezeket is frissítjük, hogy a fő script innen folytassa
OUTPUT_FILE = "karcsusitott_feed.csv"
MISSING_FILE = "hianyoznak.csv"
STATE_FILE = "state.json"

MAX_DROP_PCT = 35.0  # ha ennél többet esik a sorszám -> leállás

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

# Ezeket a neveket ismeri fel készlet oszlopként (kisbetűsítve)
KESZLET_OSZLOP_NEVEK = [
    "stock",
    "stock quantity",
    "stock_quantity",
    "_stock",
    "keszlet",
    "készlet",
    "quantity",
    "qty"
]


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def check_drop(label, previous, current, max_drop_pct):
    if previous is None or previous == 0:
        return True, f"{label}: nincs korabbi adat, ez lesz a kiindulo ertek ({current} sor)."

    drop_pct = round(100 * (previous - current) / previous, 2)

    if drop_pct > max_drop_pct:
        msg = (
            f"HIBA -- {label}: a sorok szama drasztikusan csokkent!\n"
            f"  Elozo futasnal: {previous} sor\n"
            f"  Mostani futasnal: {current} sor\n"
            f"  Csokkenes: {drop_pct}% (megengedett maximum: {max_drop_pct}%)\n"
            f"  --> Ez valoszinuleg hibas/csonka fajlt jelent, ezert a script LEALL."
        )
        return False, msg

    return True, f"{label}: OK ({previous} -> {current} sor, {drop_pct}% valtozas)"


def main():
    state = load_state()

    # === 1. KÉZZEL FELTÖLTÖTT EXPORT BEOLVASÁSA ===
    print("=== 1. KEZI EXPORT BEOLVASASA ===")
    if not os.path.exists(KEZI_EXPORT_FILE):
        print(f"HIBA: nem talalom a feltoltott fajlt: {KEZI_EXPORT_FILE}")
        print("Toltsd fel a repoba pontosan ezzel a nevvel, es inditsd ujra.")
        sys.exit(1)

    df_own = pd.read_csv(KEZI_EXPORT_FILE, encoding="utf-8-sig", dtype=str, sep=None, engine="python")
    df_own.columns = [c.strip().lower() for c in df_own.columns]
    print(f"Oszlopok a fajlban: {df_own.columns.tolist()}")

    if "id" not in df_own.columns or "sku" not in df_own.columns:
        print("HIBA: a feltoltott fajlban nincs 'ID' vagy 'SKU' oszlop.")
        sys.exit(1)

    keszlet_oszlop = None
    for nev in KESZLET_OSZLOP_NEVEK:
        if nev in df_own.columns:
            keszlet_oszlop = nev
            break

    if keszlet_oszlop is None:
        print("HIBA: nem talalok keszlet oszlopot a feltoltott fajlban.")
        print(f"Ezeket a neveket keresem: {KESZLET_OSZLOP_NEVEK}")
        sys.exit(1)

    print(f"Keszlet oszlop: '{keszlet_oszlop}'")

    df_own = df_own.rename(columns={keszlet_oszlop: "webshop_stock"})
    df_own["sku"] = df_own["sku"].astype(str).str.strip()
    df_own["id"] = df_own["id"].astype(str).str.strip()
    df_own["webshop_stock"] = df_own["webshop_stock"].fillna("").astype(str).str.strip()
    df_own = df_own[df_own["sku"] != ""]
    df_own = df_own[df_own["sku"].str.lower() != "nan"]
    df_own = df_own.drop_duplicates(subset=["sku"], keep="last")
    df_own = df_own[["id", "sku", "webshop_stock"]].copy()

    own_count = len(df_own)
    print(f"Sajat termekek szama: {own_count}")

    # === 2. NAGYKER FEED LETÖLTÉSE ===
    print("\n=== 2. NAGYKER FEED LETOLTESE ===")
    sep_char = "&" if "?" in NAGYKER_URL else "?"
    fresh_nagyker_url = f"{NAGYKER_URL}{sep_char}v={int(time.time())}"

    resp_nagyker = requests.get(fresh_nagyker_url, headers=HEADERS, timeout=120)
    resp_nagyker.raise_for_status()

    df_new = pd.read_csv(BytesIO(resp_nagyker.content), sep=";", usecols=["sku", "dealer_price", "available_stock"], dtype=str)
    df_new["sku"] = df_new["sku"].astype(str).str.strip()
    df_new = df_new[df_new["sku"] != ""]
    df_new = df_new.drop_duplicates(subset=["sku"], keep="last")
    nagyker_count = len(df_new)
    print(f"Nagyker sorok szama: {nagyker_count}")

    # === 3. VÉSZFÉKEK ===
    print("\n=== 3. VESZFEK ELLENORZES ===")
    ok_own, msg_own = check_drop("Sajat lista", state.get("own_count"), own_count, MAX_DROP_PCT)
    ok_new, msg_new = check_drop("Nagyker feed", state.get("nagyker_count"), nagyker_count, MAX_DROP_PCT)

    print(msg_own)
    print(msg_new)

    if not ok_own or not ok_new:
        print("\n>>> A FUTAS LEALL, SEMMI SEM LETT FRISSITVE. <<<")
        sys.exit(1)

    # === 4. ÖSSZEFÉSÜLÉS ===
    print("\n=== 4. OSSZEFESULES ===")
    merged = df_own.merge(df_new[["sku", "dealer_price", "available_stock"]], on="sku", how="left")

    missing_mask = merged["available_stock"].isna()
    merged["available_stock"] = merged["available_stock"].fillna("0").astype(str).str.strip()

    # === 5. VÁLTOZÁSOK: nagyker készlet vs. webshop készlet ===
    print("\n=== 5. VALTOZASOK KERESESE (nagyker vs. webshop) ===")
    uj_keszlet = pd.to_numeric(merged["available_stock"], errors="coerce")
    webshop_keszlet = pd.to_numeric(merged["webshop_stock"], errors="coerce")

    # Változás: ha a webshopban üres/hibás a készlet, vagy eltér a nagykerétől
    valtozott = webshop_keszlet.isna() | (uj_keszlet != webshop_keszlet)

    surgos_df = merged.loc[valtozott, ["id", "sku", "available_stock"]].copy()

    # Mindig felülírjuk, hogy soha ne maradjon benne egy korábbi kézi futás tartalma
    surgos_df.to_csv(KEZI_SURGOS_FILE, sep=";", index=False, encoding="utf-8-sig")

    eltunt_es_valtozott = int((valtozott & missing_mask).sum())
    print(f"-> Valtozott termekek: {len(surgos_df)} sor")
    print(f"   Ebbol a nagykernel mar nem letezik (0-ra all): {eltunt_es_valtozott}")
    print(f"-> Mentve: {KEZI_SURGOS_FILE}")

    # === 6. A FŐ SCRIPT "EMLÉKEZETÉNEK" FRISSÍTÉSE ===
    print("\n=== 6. FO SCRIPT ALLAPOTANAK FRISSITESE ===")
    final_df = merged[["id", "sku", "dealer_price", "available_stock"]].copy()
    final_df.to_csv(OUTPUT_FILE, sep=";", index=False, encoding="utf-8-sig")
    print(f"{OUTPUT_FILE} frissitve ({len(final_df)} sor) -- a fo script innen folytatja.")

    missing_df = merged.loc[missing_mask, ["id", "sku"]].copy()
    missing_df.to_csv(MISSING_FILE, sep=";", index=False, encoding="utf-8-sig")

    state["own_count"] = own_count
    state["nagyker_count"] = nagyker_count
    save_state(state)

    print("\n=== KEZI FUTAS SIKERESEN BEFEJEZVE ===")
    print("Varj par percet, utana inditsd el a WordPressben a KEZI importot.")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\nVARATLAN KIVETEL TORTENT, A FUTAS LEALL:")
        traceback.print_exc()
        sys.exit(1)
