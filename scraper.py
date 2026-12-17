from datetime import datetime
import json
import os
import random
import re
import time
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
import pandas as pd

EXCEL_FILE = "scraper_config.xlsx"
HISTORY_CSV = "price_history.csv"


def clean_price(raw_val):
  """Převede textovou cenu (např. '279,00 Kč' nebo '1 240.5') na float."""
  if raw_val is None:
    return None
  s = str(raw_val).replace("\xa0", " ").strip()
  s = re.sub(r"[^\d,\.]", "", s)
  if not s:
    return None
  if "," in s and "." in s:
    if s.rfind(",") > s.rfind("."):
      s = s.replace(".", "").replace(",", ".")
    else:
      s = s.replace(",", "")
  elif "," in s:
    s = s.replace(",", ".")
  try:
    val = float(s)
    return round(val, 2) if val > 0 else None
  except ValueError:
    return None


def load_config(excel_path):
  """Načte list 'urls' a propojí ho s metadaty z listu 'products'."""
  products_df = pd.read_excel(excel_path, sheet_name="products")
  urls_df = pd.read_excel(excel_path, sheet_name="urls")

  products_df["sku_id"] = products_df["sku_id"].astype(str).str.strip()
  urls_df["sku_id"] = urls_df["sku_id"].astype(str).str.strip()
  urls_df["pharmacy"] = urls_df["pharmacy"].astype(str).str.strip()

  # Odfiltrujeme prázdné řádky nebo řádky bez platné URL
  urls_df = urls_df[urls_df["url"].notna()].copy()
  urls_df["url"] = urls_df["url"].astype(str).str.strip()
  urls_df = urls_df[urls_df["url"].str.startswith("http")].copy()

  # Odstraníme duplicitní sloupce z urls_df, pokud by tam omylem byly
  cols_to_drop = [
      c
      for c in [
          "brand",
          "product_name",
          "form_size",
          "role",
          "benchmark_group",
      ]
      if c in urls_df.columns
  ]
  if cols_to_drop:
    urls_df = urls_df.drop(columns=cols_to_drop)

  merged = pd.merge(urls_df, products_df, on="sku_id", how="left")
  return merged


def extract_json_ld(soup):
  """Vytáhne cenu a dostupnost ze strukturovaných dat Schema.org (JSON-LD)."""
  price = None
  in_stock = True

  for script in soup.find_all("script", type="application/ld+json"):
    if not script.string:
      continue
    try:
      data = json.loads(script.string)
    except Exception:
      continue

    items = data if isinstance(data, list) else [data]
    for item in items:
      if not isinstance(item, dict):
        continue
      sub_items = item.get("@graph", [item]) if "@graph" in item else [item]
      for sub in sub_items:
        if not isinstance(sub, dict):
          continue
        offers = sub.get("offers")
        if not offers:
          continue
        offer_list = offers if isinstance(offers, list) else [offers]
        for offer in offer_list:
          if not isinstance(offer, dict):
            continue
          p = offer.get("price") or offer.get("lowPrice")
          if p is not None and price is None:
            price = clean_price(p)
          avail = str(offer.get("availability", ""))
          if "OutOfStock" in avail or "Discontinued" in avail:
            in_stock = False

  return price, in_stock


def parse_pharmacy_page(pharmacy, soup):
  """Vytáhne aktuální cenu, původní cenu, dostupnost a čistý promo kód/slevu."""
  price = None
  original_price = None
  in_stock = True
  promo_note = ""
  pharm_lower = pharmacy.lower()

  # 1. Ceny podle konkrétní lékárny
  if "alphega" in pharm_lower:
    tag = soup.select_one("div.mainPrice")
    if tag:
      price = clean_price(tag.get_text())

  elif "alza" in pharm_lower:
    title_tag = soup.find("title")
    if title_tag:
      match = re.search(r"za\s+([\d\s,\.]+)\s*Kč", title_tag.get_text())
      if match:
        price = clean_price(match.group(1))
    j_price, in_stock = extract_json_ld(soup)
    if not price and j_price:
      price = j_price
    if not price:
      tag = soup.select_one(
          "span.price-box__price, span.price-box__primary-price__value"
      )
      if tag:
        price = clean_price(tag.get_text())

  elif "max" in pharm_lower:
    tag = soup.select_one("span.price-text")
    if tag:
      price = clean_price(tag.get_text())

  elif "euc" in pharm_lower:
    meta = soup.find("meta", property="product:price")
    if meta and meta.get("content"):
      price = clean_price(meta.get("content"))
    if not price:
      tag = soup.select_one("span.product--price")
      if tag:
        price = clean_price(tag.get_text())

  elif "lemon" in pharm_lower:
    curr_tag = soup.select_one("div.price-current")
    old_tag = soup.select_one("div.price-old")
    if curr_tag:
      price = clean_price(curr_tag.get_text())
    if old_tag:
      original_price = clean_price(old_tag.get_text())

  elif "pilulka" in pharm_lower:
    price, in_stock = extract_json_ld(soup)
    if not price:
      meta = soup.find("meta", property="product:price:amount")
      if meta and meta.get("content"):
        price = clean_price(meta.get("content"))
    if not price:
      tag = soup.select_one(
          "[data-test='price'], .js-price-final, .product-price__price,"
          " span.price, div.price"
      )
      if tag:
        price = clean_price(tag.get_text())

  else:
    price, in_stock = extract_json_ld(soup)

  # 2. Kontrola dostupnosti (pro vybranou variantu produktu)
  main_area = soup.find("main") or soup

  if "max" in pharm_lower or "euc" in pharm_lower:
    # U Dr. Maxe bereme dostupnost z JSON-LD (ne z vedlejších vyprodaných příchutí)
    _, json_in_stock = extract_json_ld(soup)
    in_stock = json_in_stock
    if in_stock:
      buy_btn = soup.select_one(
          "[data-test='add-to-cart'], button.btn-primary, div.buy-box"
      )
      if buy_btn:
        btn_text = buy_btn.get_text(" ", strip=True).lower()
        if any(
            p in btn_text
            for p in ["vyprodáno", "nedostupné", "hlídat dostupnost"]
        ):
          in_stock = False
  else:
    main_text = " ".join(main_area.get_text().split()).lower()
    out_of_stock_phrases = [
        "momentálně nedostupné",
        "dočasně nedostupné",
        "zboží je vyprodáno",
        "vyprodáno",
        "není skladem",
        "nelze koupit",
        "hlídat dostupnost",
        "ukončený prodej",
    ]
    if any(phrase in main_text for phrase in out_of_stock_phrases):
      in_stock = False

# 3. Detekce reálných slevových kódů a procentuálních slev (bez falešných '1+1')
  promo_patterns = [
      r"(s\s+použitím\s+k[oó]du\s+[A-Z0-9\-]{3,20})",
      r"(s\s+k[oó]dem\s+[A-Z0-9\-]{3,20})",
      r"(sleva\s+\d{1,2}\s*%)",
  ]

  if "lékárna" in pharm_lower or "lekarna.cz" in pharm_lower:
    # Přesný šedý box s promo kódem přímo pod obrázkem produktu
    lekarna_box = soup.select_one(
        "#snippet--productDetailTitle div.bg-gray-100.rounded-lg,"
        " #snippet--productDetailTitle div.test-variant"
    )
    if lekarna_box:
      promo_source_text = " ".join(lekarna_box.get_text(" ", strip=True).split())
    else:
      promo_source_text = ""
  else:
    full_main_text = " ".join(main_area.get_text(" ", strip=True).split())
    promo_source_text = full_main_text[:2800]

  found_promos = []
  for pattern in promo_patterns:
    matches = re.findall(pattern, promo_source_text, flags=re.IGNORECASE)
    for m in matches:
      clean_m = " ".join(m.split()).strip()
      if clean_m and clean_m.lower() not in [x.lower() for x in found_promos]:
        found_promos.append(clean_m)

  if found_promos:
    if "lékárna" in pharm_lower or "lekarna.cz" in pharm_lower:
      promo_note = found_promos[0]
    else:
      promo_note = " | ".join(found_promos[:2])

  return price, original_price, in_stock, promo_note

HEADERS_BASE = {
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "cs-CZ,cs;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}

IMPERSONATE_PROFILES = ["chrome124", "chrome120", "safari17_0"]


def fetch_with_retry(url, max_retries=3):
  """Stáhne stránku s realistickými hlavičkami a střídáním TLS profilů."""
  last_error = None
  for attempt in range(1, max_retries + 1):
    profile = IMPERSONATE_PROFILES[(attempt - 1) % len(IMPERSONATE_PROFILES)]
    try:
      resp = cffi_requests.get(
          url,
          headers=HEADERS_BASE,
          impersonate=profile,
          timeout=30,
          allow_redirects=True,
      )
      if resp.status_code == 200:
        return resp, None
      last_error = f"HTTP_{resp.status_code}"
      if resp.status_code in (403, 429, 503) and attempt < max_retries:
        wait_sec = random.uniform(3.0, 6.0)
        print(
            f"[{last_error}, zkouším profil {profile} po {wait_sec:.0f}s"
            f" ({attempt}/{max_retries})] ",
            end="",
        )
        time.sleep(wait_sec)
        continue
      return resp, last_error
    except Exception as e:
      last_error = e
      if attempt < max_retries:
        wait_sec = random.uniform(8.0, 14.0) * attempt
        print(
            f"[Timeout/chyba, čekám {wait_sec:.0f}s a zkouším znovu"
            f" ({attempt}/{max_retries})] ",
            end="",
        )
        time.sleep(wait_sec)
  return None, last_error



def run_scraper():
  print(
      f"[{datetime.now().strftime('%H:%M:%S')}] Načítám konfiguraci z"
      f" {EXCEL_FILE}..."
  )
  config_df = load_config(EXCEL_FILE)
  # Náhodné promíchání pořadí odkazů (chrání proti blokaci/timeoutům při sériových dotazech)
  config_df = config_df.sample(frac=1, random_state=None).reset_index(drop=True)
  total = len(config_df)
  print(f"Celkem ke stažení: {total} produktových odkazů.\n")

  today_str = datetime.now().strftime("%Y-%m-%d")
  results = []

  for idx, row in config_df.iterrows():
    sku = str(row["sku_id"])
    pharm = str(row["pharmacy"])
    url = str(row["url"])
    raw_name = row.get("product_name")
    prod_name = str(raw_name) if pd.notna(raw_name) else f"[NEZNÁMÉ SKU: {sku}]"

    print(f"[{idx+1}/{total}] {pharm:14} | {prod_name[:35]:35} -> ", end="")

    price = None
    orig_price = None
    in_stock = None
    promo_note = ""
    status = "OK"

    resp, err = fetch_with_retry(url, max_retries=3)

    if resp is not None:
      if resp.status_code == 200:
        soup = BeautifulSoup(resp.text, "html.parser")
        price, orig_price, in_stock, promo_note = parse_pharmacy_page(
            pharm, soup
        )

        if price is None:
          status = "PARSE_FAILED"
          print("CHYBA (cena nenalezena v HTML)")
        else:
          akce_info = f" (původně {orig_price} Kč)" if orig_price else ""
          sklad_info = "Skladem" if in_stock else "VYPRODÁNO"
          promo_info = f" | AKCE: {promo_note}" if promo_note else ""
          print(f"{price} Kč{akce_info} | {sklad_info}{promo_info}")
      else:
        status = f"HTTP_{resp.status_code}"
        print(f"CHYBA HTTP {resp.status_code}")
    else:
      status = "CONN_ERROR"
      print(f"CHYBA SPOJENÍ: {err}")

    results.append({
        "date": today_str,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sku_id": sku,
        "brand": row.get("brand", "") if pd.notna(row.get("brand")) else "",
        "product_name": prod_name,
        "form_size": (
            row.get("form_size", "") if pd.notna(row.get("form_size")) else ""
        ),
        "role": row.get("role", "") if pd.notna(row.get("role")) else "",
        "benchmark_group": (
            row.get("benchmark_group", "")
            if pd.notna(row.get("benchmark_group"))
            else ""
        ),
        "pharmacy": pharm,
        "price_czk": price,
        "original_price_czk": orig_price,
        "in_stock": in_stock,
        "promo_note": promo_note,
        "status": status,
        "url": url,
    })

    if idx < total - 1:
      time.sleep(random.uniform(2.5, 4.5))

  new_df = pd.DataFrame(results)

  if os.path.exists(HISTORY_CSV):
    old_df = pd.read_csv(HISTORY_CSV, sep=";")
    keys_today = set(zip(new_df["date"], new_df["sku_id"], new_df["pharmacy"]))
    mask = [
        (d, s, p) not in keys_today
        for d, s, p in zip(old_df["date"], old_df["sku_id"], old_df["pharmacy"])
    ]
    final_df = pd.concat([old_df[mask], new_df], ignore_index=True)
  else:
    final_df = new_df

  final_df = final_df.sort_values(
      by=["date", "sku_id", "pharmacy"]
  ).reset_index(drop=True)
  final_df.to_csv(HISTORY_CSV, sep=";", index=False, encoding="utf-8-sig")
  print(
      f"\nHotovo! Data uložena do '{HISTORY_CSV}' (celkem {len(final_df)} řádků v"
      " historii)."
  )


if __name__ == "__main__":
  run_scraper()
