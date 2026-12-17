import os
import pandas as pd
import plotly.express as px
import streamlit as st

# --- KONFIGURACE STRÁNKY ---
st.set_page_config(
    page_title="Cenový monitoring lékáren | OTC Produkty",
    page_icon="💊",
    layout="wide",
)

HISTORY_CSV = "price_history.csv"


def format_czk(val):
  """Převede číslo na formát '1 234,50'."""
  if pd.isna(val):
    return "-"
  return f"{val:,.2f}".replace(",", " ").replace(".", ",")


def role_priority(role_val):
  """Vrátí řadicí prioritu: Náš produkt vždy první (0), Benchmark druhý (1)."""
  s = str(role_val).strip().lower()
  if "náš" in s or "nas" in s:
    return 0
  if "benchmark" in s:
    return 1
  return 2


def sort_by_role(df_in):
  """Seřadí DataFrame tak, aby nahoře byly vždy 'Náš produkt' a pak 'Benchmark'."""
  if df_in.empty or "role" not in df_in.columns:
    return df_in
  tmp = df_in.copy()
  tmp["_role_order"] = tmp["role"].apply(role_priority)
  sort_cols = ["_role_order"]
  for c in ["brand", "product_name", "pharmacy"]:
    if c in tmp.columns:
      sort_cols.append(c)
  tmp = tmp.sort_values(by=sort_cols).drop(columns=["_role_order"])
  return tmp


@st.cache_data(ttl=60)
def load_data():
  if not os.path.exists(HISTORY_CSV):
    return pd.DataFrame()
  df = pd.read_csv(HISTORY_CSV, sep=";")
  df["date_dt"] = pd.to_datetime(
      df["date"], dayfirst=True, errors="coerce"
  ).fillna(pd.to_datetime(df["date"], errors="coerce"))
  df["date_str"] = df["date_dt"].dt.strftime("%d.%m.%Y")
  df["price_czk"] = pd.to_numeric(df["price_czk"], errors="coerce")
  if "original_price_czk" in df.columns:
    df["original_price_czk"] = pd.to_numeric(
        df["original_price_czk"], errors="coerce"
    )
  return df


df = load_data()

if df.empty:
  st.warning(
      f"Soubor `{HISTORY_CSV}` nebyl nalezen nebo je prázdný. Spusť nejdříve"
      " `scraper.py`."
  )
  st.stop()

# --- LEVÝ PANEL (FILTRY) ---
st.sidebar.markdown("## 🔍 Filtry")
st.sidebar.markdown("### 📅 Časové období")

available_dates = (
    df[["date_dt", "date_str"]]
    .dropna()
    .drop_duplicates()
    .sort_values("date_dt", ascending=False)
)
selected_date_str = st.sidebar.selectbox(
    "Datum pro cenovou matici a přehled",
    options=available_dates["date_str"].tolist(),
    index=0,
)

period_option = st.sidebar.radio(
    "Období pro graf vývoje cen",
    options=[
        "Posledních 7 dní",
        "Posledních 30 dní",
        "Všechna data",
        "Vlastní rozsah",
    ],
    index=2,
)

min_dt = df["date_dt"].min().date()
max_dt = df["date_dt"].max().date()

if period_option == "Posledních 7 dní":
  start_date = max_dt - pd.Timedelta(days=6)
  end_date = max_dt
elif period_option == "Posledních 30 dní":
  start_date = max_dt - pd.Timedelta(days=29)
  end_date = max_dt
elif period_option == "Vlastní rozsah":
  date_range = st.sidebar.date_input(
      "Vyber rozsah",
      value=(min_dt, max_dt),
      min_value=min_dt,
      max_value=max_dt,
  )
  if isinstance(date_range, tuple) and len(date_range) == 2:
    start_date, end_date = date_range
  else:
    start_date, end_date = min_dt, max_dt
else:
  start_date, end_date = min_dt, max_dt

st.sidebar.markdown("---")
st.sidebar.markdown("### 🎯 Výběr položek")


def ordered_unique(series, custom_sort=None):
  vals = [str(x) for x in series.unique() if pd.notna(x) and str(x).strip() != ""]
  if custom_sort:
    return sorted(vals, key=custom_sort)
  return sorted(vals)


# Pomocné mapy pro řazení značek a kategorií podle toho, zda patří pod "Náš produkt"
role_by_brand = (
    df.groupby("brand")["role"].apply(lambda s: min(role_priority(x) for x in s)).to_dict()
)
role_by_group = (
    df.groupby("benchmark_group")["role"]
    .apply(lambda s: min(role_priority(x) for x in s))
    .to_dict()
)


def checkbox_expander_filter(label, options, key_prefix, sort_fn=None):
  """Rozbalovací filtr ve stylu Excelu s jediným přepínačem '(Vybrat vše)'."""
  clean_opts = [
      str(x) for x in options if pd.notna(x) and str(x).strip() != ""
  ]
  clean_opts = list(dict.fromkeys(clean_opts))
  clean_opts = sorted(clean_opts, key=sort_fn) if sort_fn else sorted(clean_opts)

  if not clean_opts:
    return []

  all_key = f"{key_prefix}_select_all"
  if all_key not in st.session_state:
    st.session_state[all_key] = True
  for opt in clean_opts:
    k = f"{key_prefix}_{opt}"
    if k not in st.session_state:
      st.session_state[k] = True

  def on_toggle_all():
    new_val = st.session_state[all_key]
    for opt in clean_opts:
      st.session_state[f"{key_prefix}_{opt}"] = new_val

  with st.sidebar.expander(label, expanded=False):
    st.checkbox("(Vybrat vše)", key=all_key, on_change=on_toggle_all)
    selected = []
    for opt in clean_opts:
      if st.checkbox(opt, key=f"{key_prefix}_{opt}"):
        selected.append(opt)
    return selected


sel_roles = checkbox_expander_filter(
    "Typ produktu (Role)",
    df["role"].unique(),
    "role",
    sort_fn=lambda x: (role_priority(x), x),
)
sel_groups = checkbox_expander_filter(
    "Kategorie / Skupina",
    df["benchmark_group"].unique(),
    "grp",
    sort_fn=lambda x: (role_by_group.get(x, 2), x),
)
sel_brands = checkbox_expander_filter(
    "Značka (Brand)",
    df["brand"].unique(),
    "brd",
    sort_fn=lambda x: (role_by_brand.get(x, 2), x),
)
sel_pharms = checkbox_expander_filter(
    "Lékárenské e-shopy", df["pharmacy"].unique(), "phm"
)

# --- APLIKACE FILTRŮ ---
filtered_df = df[
    df["role"].astype(str).isin(sel_roles)
    & df["benchmark_group"].astype(str).isin(sel_groups)
    & df["brand"].astype(str).isin(sel_brands)
    & df["pharmacy"].astype(str).isin(sel_pharms)
].copy()

matrix_day_df = sort_by_role(
    filtered_df[filtered_df["date_str"] == selected_date_str].copy()
)
trend_df = sort_by_role(
    filtered_df[
        (filtered_df["date_dt"].dt.date >= start_date)
        & (filtered_df["date_dt"].dt.date <= end_date)
    ].copy()
)

# --- HLAVIČKA ---
st.title("💊 Cenový monitoring OTC produktů")
st.caption(f"Aktuální pohled k datu: **{selected_date_str}**")

if matrix_day_df.empty:
  st.info("Pro zvolenou kombinaci filtrů a datum nejsou k dispozici žádná data.")
  st.stop()

# --- KPI KARTY (VČETNĚ AKCÍ) ---
valid_prices = matrix_day_df["price_czk"].dropna()
avg_price = valid_prices.mean() if not valid_prices.empty else 0
num_products = matrix_day_df["product_name"].nunique()
num_pharms = matrix_day_df["pharmacy"].nunique()
in_stock_pct = (
    (matrix_day_df["in_stock"].astype(str).str.lower() == "true").mean() * 100
    if "in_stock" in matrix_day_df.columns
    else 100
)
num_promos = (
    (
        matrix_day_df["promo_note"].notna()
        & (matrix_day_df["promo_note"].astype(str).str.strip() != "")
    ).sum()
    if "promo_note" in matrix_day_df.columns
    else 0
)

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Sledovaných produktů", num_products)
k2.metric("Aktivních lékáren", num_pharms)
k3.metric("Průměrná cena", f"{format_czk(avg_price)} Kč")
k4.metric("Dostupnost skladem", f"{in_stock_pct:.1f} %")
k5.metric("Zachycené akce / kódy", int(num_promos))

st.markdown("---")

# --- CENOVÁ MATICE (S DYNAMICKOU VÝŠKOU A ŘAZENÍM: NÁŠ PRODUKT -> BENCHMARK) ---
st.subheader("📊 Cenová matice (Kč)")

pivot_df = matrix_day_df.pivot_table(
    index=["role", "brand", "product_name"],
    columns="pharmacy",
    values="price_czk",
    aggfunc="min",
)
# Seřazení řádků: Náš produkt vždy nahoře, pak Benchmark
pivot_df = pivot_df.reset_index()
pivot_df = sort_by_role(pivot_df)
pivot_df = pivot_df.set_index(["brand", "product_name", "role"])
pivot_df.index.names = ["Značka", "Produkt", "Role"]


def highlight_min_max(row):
  styles = [""] * len(row)
  numeric_vals = pd.to_numeric(row, errors="coerce")
  if numeric_vals.notna().sum() > 1:
    r_min = numeric_vals.min()
    r_max = numeric_vals.max()
    for i, val in enumerate(numeric_vals):
      if pd.notna(val):
        if val == r_min:
          styles[i] = (
              "background-color: #eef7f0; color: #1e7e34; font-weight: 600;"
          )
        elif val == r_max:
          styles[i] = "background-color: #fdf2f2; color: #b02a37;"
  return styles


styled_df = pivot_df.style.apply(highlight_min_max, axis=1).format(
    lambda x: format_czk(x) if pd.notna(x) else "-"
)

# Dynamická výška tabulky podle počtu zobrazených řádků (bez prázdného bílého místa dole)
row_h = 38
dynamic_height = min(650, max(120, (len(pivot_df) + 1) * row_h + 15))
st.dataframe(
    styled_df, use_container_width=True, height=dynamic_height, row_height=row_h
)

st.markdown("---")

# --- UPOZORNĚNÍ NA SLEVOVÉ KÓDY (NA PLNOU ŠÍŘKU) ---
st.subheader("🚨 Upozornění trhu: Slevové kódy a dostupnost")

st.markdown("**🏷️ Zachycené slevové kódy a akce**")
if "promo_note" in matrix_day_df.columns:
  promo_table = matrix_day_df[
      matrix_day_df["promo_note"].notna()
      & (matrix_day_df["promo_note"].astype(str).str.strip() != "")
  ][["role", "pharmacy", "brand", "product_name", "price_czk", "promo_note"]].copy()

  if promo_table.empty:
    st.info(
        "U vybraných produktů nebyly v tento den zachyceny žádné promo kódy."
    )
  else:
    promo_table = sort_by_role(promo_table)
    storewide_keywords = [
        "ALZADNY",
        "LEKARNA",
        "LÉKÁRNA",
        "DRMAX",
        "BENU",
        "PILULKA",
        "MAGISTRA",
        "ALPHEGA",
        "LEMON",
        "EUC",
        "BLACKFRIDAY",
        "VANOCE",
        "VÁNOCE",
        "KUPON",
    ]

    def classify_promo(row):
      note_upper = str(row["promo_note"]).upper()
      brand_token = (
          str(row["brand"]).upper().split()[0]
          if pd.notna(row["brand"]) and str(row["brand"]).strip()
          else ""
      )
      if brand_token and len(brand_token) >= 3 and brand_token in note_upper:
        return "🎯 Brand / produkt"
      if any(kw in note_upper for kw in storewide_keywords):
        return "🏬 Plošná akce e-shopu"
      return "🎯 Brand / produkt"

    promo_table["Typ akce"] = promo_table.apply(classify_promo, axis=1)

    available_promo_types = sorted(promo_table["Typ akce"].unique().tolist())
    selected_promo_types = st.multiselect(
        "Zobrazit typ akce:",
        options=available_promo_types,
        default=available_promo_types,
        key="promo_type_filter",
    )

    filtered_promo = promo_table[
        promo_table["Typ akce"].isin(selected_promo_types)
    ].copy()

    if filtered_promo.empty:
      st.info("Vyber alespoň jeden typ akce ve filtru výše.")
    else:
      filtered_promo["price_czk"] = filtered_promo["price_czk"].apply(
          lambda x: f"{format_czk(x)} Kč" if pd.notna(x) else "-"
      )
      filtered_promo = filtered_promo[[
          "role",
          "pharmacy",
          "brand",
          "product_name",
          "price_czk",
          "Typ akce",
          "promo_note",
      ]]
      filtered_promo.columns = [
          "Role",
          "Lékárna",
          "Značka",
          "Produkt",
          "Cena",
          "Typ akce",
          "Akce / Kód",
      ]
      st.dataframe(filtered_promo, use_container_width=True, hide_index=True)

st.markdown("<div style='height: 16px;'></div>", unsafe_allow_html=True)

# --- VYPRODANÉ PRODUKTY (POD PROMO TABULKOU) ---
st.markdown("**❌ Vyprodáno / Není skladem**")
if "in_stock" in matrix_day_df.columns:
  out_table = matrix_day_df[
      matrix_day_df["in_stock"].astype(str).str.lower() == "false"
  ][["role", "pharmacy", "brand", "product_name", "price_czk"]].copy()

  if out_table.empty:
    st.success("Všechny vybrané produkty jsou skladem.")
  else:
    out_table = sort_by_role(out_table)
    out_table["price_czk"] = out_table["price_czk"].apply(
        lambda x: f"{format_czk(x)} Kč" if pd.notna(x) else "-"
    )
    out_table.columns = ["Role", "Lékárna", "Značka", "Produkt", "Poslední cena"]
    st.dataframe(out_table, use_container_width=True, hide_index=True)

st.markdown("---")

# --- CENOVÁ ANALÝZA & ODCHYLKY OD TRHU ---
st.subheader("📐 Cenová analýza & Odchylky od trhu")
c_idx, c_cat = st.columns(2)

with c_idx:
  st.markdown("**📊 Cenový index e-shopů (průměrná odchylka od průměru trhu)**")
  prod_avg = matrix_day_df.groupby("product_name")["price_czk"].transform(
      "mean"
  )
  idx_df = matrix_day_df.copy()
  idx_df["diff_pct"] = (idx_df["price_czk"] - prod_avg) / prod_avg * 100
  pharm_idx = (
      idx_df.groupby("pharmacy")["diff_pct"]
      .mean()
      .dropna()
      .sort_values()
      .reset_index()
  )
  if not pharm_idx.empty:
    fig_idx = px.bar(
        pharm_idx,
        x="diff_pct",
        y="pharmacy",
        orientation="h",
        labels={"diff_pct": "Odchylka od průměru (%)", "pharmacy": "Lékárna"},
        text=pharm_idx["diff_pct"].apply(lambda x: f"{x:+.1f} %"),
        color="diff_pct",
        color_continuous_scale=["#a3cfbb", "#f8f9fa", "#f1aeb5"],
    )
    fig_idx.update_layout(
        showlegend=False,
        coloraxis_showscale=False,
        height=350,
        margin=dict(l=10, r=10, t=10, b=10),
    )
    st.plotly_chart(fig_idx, use_container_width=True)

with c_cat:
  st.markdown("**⚖️ Srovnání podle kategorií: Náš produkt vs. Benchmark**")
  cat_pivot = matrix_day_df.pivot_table(
      index="benchmark_group",
      columns="role",
      values="price_czk",
      aggfunc="mean",
  ).reset_index()

  if "Benchmark" in cat_pivot.columns and "Náš produkt" in cat_pivot.columns:
    cat_pivot["Rozdíl (Kč)"] = (
        cat_pivot["Náš produkt"] - cat_pivot["Benchmark"]
    )
    cat_pivot["Rozdíl (%)"] = (
        (cat_pivot["Náš produkt"] - cat_pivot["Benchmark"])
        / cat_pivot["Benchmark"]
        * 100
    )
    cat_disp = cat_pivot.copy()
    cat_disp["Benchmark"] = cat_disp["Benchmark"].apply(format_czk)
    cat_disp["Náš produkt"] = cat_disp["Náš produkt"].apply(format_czk)
    cat_disp["Rozdíl (Kč)"] = cat_disp["Rozdíl (Kč)"].apply(
        lambda x: f"{x:+.2f}".replace(".", ",") if pd.notna(x) else "-"
    )
    cat_disp["Rozdíl (%)"] = cat_disp["Rozdíl (%)"].apply(
        lambda x: f"{x:+.1f} %" if pd.notna(x) else "-"
    )
    cat_disp.columns = [
        "Kategorie",
        "Benchmark (Ø Kč)",
        "Náš produkt (Ø Kč)",
        "Rozdíl (Kč)",
        "Rozdíl (%)",
    ]
    st.dataframe(cat_disp, use_container_width=True, hide_index=True)
  else:
    st.info(
        "Pro srovnání kategorií musí být ve filtru vybrané obě role (Náš produkt"
        " i Benchmark)."
    )

st.markdown("---")

# --- GRAF VÝVOJE CEN V ČASE ---
st.subheader("📈 Vývoj cen v čase")
prod_role_map = (
    trend_df.groupby("product_name")["role"]
    .apply(lambda s: min(role_priority(x) for x in s))
    .to_dict()
)
prod_options = sorted(
    trend_df["product_name"].dropna().unique().tolist(),
    key=lambda x: (prod_role_map.get(x, 2), x),
)
if prod_options:
  selected_trend_prod = st.selectbox(
      "Vyber produkt pro zobrazení cenového vývoje:", options=prod_options
  )
  prod_trend = (
      trend_df[trend_df["product_name"] == selected_trend_prod]
      .sort_values("date_dt")
      .copy()
  )
  if not prod_trend.empty:
    fig_trend = px.line(
        prod_trend,
        x="date_dt",
        y="price_czk",
        color="pharmacy",
        markers=True,
        labels={
            "date_dt": "Datum",
            "price_czk": "Cena (Kč)",
            "pharmacy": "Lékárna",
        },
    )
    fig_trend.update_layout(
        hovermode="x unified",
        height=400,
        margin=dict(l=10, r=10, t=20, b=10),
    )
    st.plotly_chart(fig_trend, use_container_width=True)