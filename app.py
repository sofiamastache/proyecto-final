"""
Despensa Inteligente - Proyecto Final de Visualizacion de Datos
Dashboard en Streamlit que integra 3 APIs abiertas (sin API key):
  1. TheMealDB       -> recetas e ingredientes
  2. Open Food Facts -> Nutri-Score, Eco-Score y calorias de los ingredientes que faltan
  3. TheCocktailDB   -> bebida que acompana el plato con lo que ya tienes

Ejecutar:  streamlit run app.py
"""
import html
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import altair as alt
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Despensa Inteligente", page_icon=":material/skillet:", layout="wide")

# ----------------------------------------------------------------------------
# Configuracion
# ----------------------------------------------------------------------------
MEALDB = "https://www.themealdb.com/api/json/v1/1"
COCKTAILDB = "https://www.thecocktaildb.com/api/json/v1/1"
OFF_SEARCH = "https://search.openfoodfacts.org/search"
HEADERS = {"User-Agent": "DespensaInteligente/1.0 (proyecto escolar Tec de Monterrey)"}

# Sugerencias (en ingles, como las entienden las APIs). La usuaria tambien puede escribir las suyas.
SUGGESTIONS = [
    "chicken", "beef", "pork", "salmon", "eggs", "rice", "spaghetti", "potatoes",
    "onions", "garlic", "tomatoes", "carrots", "mushrooms", "milk", "butter",
    "flour", "olive oil", "lime", "lemon", "cheese", "bread", "avocado",
]
BASICS = {"salt", "pepper", "black pepper", "water", "oil", "vegetable oil", "sea salt"}

NUTRI_COLORS = {"a": "#1a9850", "b": "#91cf60", "c": "#fee08b",
                "d": "#fc8d59", "e": "#d73027", "?": "#bdbdbd"}
GRADE_NUM = {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}

HEADER_HTML = """
<style>
.di-hero {background:#EFE9DC; border:1px solid #DDD5C4; border-radius:14px;
          padding:28px 32px 24px; margin-bottom:8px;}
.di-marca {font-size:.8rem; letter-spacing:.14em; text-transform:uppercase;
           color:#5B7B3A; font-weight:700; margin:0 0 6px;}
.di-titulo {font-size:2.1rem; line-height:1.15; font-weight:700; color:#2B2A24; margin:0;}
.di-sub {font-size:1rem; color:#5E5B50; margin:10px 0 18px; max-width:46rem;}
.di-chips {display:flex; flex-wrap:wrap; gap:8px;}
.di-chip {background:#FAF7F0; border:1px solid #CFC6B2; border-radius:999px;
          padding:5px 14px; font-size:.85rem; color:#2B2A24;}
.di-chip b {color:#5B7B3A;}
</style>
<div class="di-hero">
  <p class="di-marca">Despensa Inteligente</p>
  <p class="di-titulo">Cocina con lo que ya tienes.<br>Compra solo lo necesario.</p>
  <p class="di-sub">Te mostramos qué puedes cocinar hoy con tu alacena, qué te falta comprar
  y qué tan saludable y sostenible es, para decidir en segundos y que cada peso rinda más.</p>
  <div class="di-chips">
    <span class="di-chip"><b>Recetas</b> según tu alacena</span>
    <span class="di-chip"><b>Lista de súper</b> solo con lo que falta</span>
    <span class="di-chip"><b>Nutri-Score y Eco-Score</b> de cada compra</span>
  </div>
</div>
"""

# ----------------------------------------------------------------------------
# Capa de APIs: cache + reintentos + manejo de errores
# ----------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_json(url, params=()):
    """GET con cache de 1 hora. Si falla despues de 3 intentos lanza RuntimeError
    (st.cache_data NO guarda las excepciones, asi que un error no se queda en cache)."""
    ultimo = None
    for intento in range(3):
        try:
            r = requests.get(url, params=dict(params), headers=HEADERS, timeout=8)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            ultimo = e
            time.sleep(0.5 * (intento + 1))
    raise RuntimeError(str(ultimo))


def safe(api, url, params=None):
    """Llama a la API; si falla registra cual fallo y regresa None (la app sigue funcionando)."""
    try:
        return fetch_json(url, tuple(sorted((params or {}).items())))
    except RuntimeError:
        st.session_state["fallas"].add(api)
        return None


def as_list(value):
    """Las APIs regresan null o 'None Found' cuando no hay resultados."""
    return value if isinstance(value, list) else []


# ---- TheMealDB --------------------------------------------------------------
def variantes(term):
    """TheMealDB busca el nombre exacto: si 'egg' no da nada, probamos 'eggs' (y al reves)."""
    alterno = term[:-1] if term.endswith("s") else term + "s"
    return [term, alterno]


def meals_by_ingredient(term):
    for v in variantes(term):
        d = safe("TheMealDB", f"{MEALDB}/filter.php", {"i": v.replace(" ", "_")})
        lista = as_list((d or {}).get("meals"))
        if lista:
            return lista
    st.session_state["sin_resultado"].add(term)
    return []


def meal_detail(meal_id):
    d = safe("TheMealDB", f"{MEALDB}/lookup.php", {"i": meal_id})
    lst = as_list((d or {}).get("meals"))
    return lst[0] if lst else None


# ---- Open Food Facts --------------------------------------------------------
def off_lookup(ingredient):
    """Nutri-Score, Eco-Score y kcal/100g de un ingrediente (moda de los primeros productos)."""
    # Solo productos que ya tienen Nutri-Score. Open Food Facts renombró el Eco-Score a
    # "environmental score", por eso el campo ecoscore_grade ya no existe.
    d = safe("Open Food Facts", OFF_SEARCH, {
        "q": f"{ingredient} nutriscore_grade:(a OR b OR c OR d OR e)", "page_size": 10,
        "fields": "product_name,nutriscore_grade,environmental_score_grade,nutriments",
    })
    hits = as_list((d or {}).get("hits"))
    nutri = Counter(h["nutriscore_grade"] for h in hits if h.get("nutriscore_grade") in GRADE_NUM)
    eco = Counter(h["environmental_score_grade"] for h in hits
                  if h.get("environmental_score_grade") in GRADE_NUM)
    kcals = []
    for h in hits:
        n = h.get("nutriments")
        if not isinstance(n, dict):
            continue
        if isinstance(n.get("energy-kcal_100g"), (int, float)):
            kcals.append(n["energy-kcal_100g"])
        elif isinstance(n.get("energy_100g"), (int, float)):  # kJ -> kcal
            kcals.append(n["energy_100g"] / 4.184)
    return {
        "nutri": nutri.most_common(1)[0][0] if nutri else "?",
        "eco": eco.most_common(1)[0][0] if eco else "?",
        "kcal": round(sum(kcals) / len(kcals)) if kcals else None,
    }


# ---- TheCocktailDB ----------------------------------------------------------
# Con la llave gratuita, filter.php?i= solo regresa UNA bebida por ingrediente.
# Por eso bajamos el catalogo completo por letra inicial (search.php?f=), que si trae
# los ingredientes de cada bebida, y cruzamos contra la alacena aqui mismo.
LETRAS = "abcdefghijklmnopqrstuvwxyz0123456789"
BASICOS_BEBIDA = {"water", "ice", "salt"}


def _get_con_reintentos(url, params):
    for intento in range(3):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=8)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(0.5 * (intento + 1))
    return None


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def catalogo_bebidas():
    """Todas las bebidas de TheCocktailDB con sus ingredientes (cache de 24 h).
    Si CUALQUIER letra falla lanza RuntimeError: asi no se guarda en cache un catalogo
    incompleto por 24 horas y se vuelve a intentar en la siguiente carga."""
    with ThreadPoolExecutor(max_workers=8) as ex:
        respuestas = list(ex.map(lambda l: _get_con_reintentos(f"{COCKTAILDB}/search.php", {"f": l}),
                                 LETRAS))
    if any(r is None for r in respuestas):
        raise RuntimeError("TheCocktailDB no respondió completo")
    bebidas = []
    for r in respuestas:
        for d in as_list(r.get("drinks")):
            ings = [(d.get(f"strIngredient{k}") or "").strip() for k in range(1, 16)]
            tipo = (d.get("strAlcoholic") or "").strip().lower()
            bebidas.append({"id": d["idDrink"], "nombre": d["strDrink"], "foto": d.get("strDrinkThumb"),
                            "alcohol": tipo != "non alcoholic",
                            "ingredientes": [i for i in ings if i]})
    return bebidas


def formas(item):
    """'tomatoe' (de 'tomatoes') tambien debe encontrar 'tomato juice'; 'cherrie' -> 'cherry'."""
    f = {item}
    if item.endswith("oe"):
        f.add(item[:-1])
    if item.endswith("ie"):
        f.add(item[:-2] + "y")
    return f


def patron(items):
    """Un solo regex por palabra completa para todos los items: 'ice' no cuenta dentro de 'juice'."""
    todas = sorted({f for i in items if i for f in formas(i)}, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(map(re.escape, todas)) + r")\b") if todas else None


def drinks_for_plan(terms, en_lista, solo_sin_alcohol, con_basicos, top_n=6):
    """Ordena las bebidas por: cuántos ingredientes ya tienes, luego cuántos ya vas a comprar
    para tu receta, y al final cuántos tendrías que comprar de más.
    Regresa (bebidas, hubo_falla)."""
    try:
        catalogo = catalogo_bebidas()
    except RuntimeError:
        st.session_state["fallas"].add("TheCocktailDB")
        return [], True
    p_alacena = patron(norm(t) for t in terms)
    lista = [norm(i) for i in en_lista]
    p_lista = patron(lista)
    basicos = {norm(b) for b in BASICOS_BEBIDA} if con_basicos else set()
    filas = []
    for b in catalogo:
        if solo_sin_alcohol and b["alcohol"]:
            continue
        tengo, en_compras, extra, reales = [], [], [], 0
        for ing in b["ingredientes"]:
            ni = norm(ing)
            if ni in basicos:  # exacto: 'tonic water' o 'ice cream' NO son basicos
                tengo.append(ing)
            elif p_alacena and p_alacena.search(ni):
                tengo.append(ing)
                reales += 1
            elif (p_lista and p_lista.search(ni)) or any(ni in formas(x) for x in lista):
                en_compras.append(ing)
            else:
                extra.append(ing)
        filas.append({**b, "tengo": tengo, "en_compras": en_compras, "extra": extra,
                      "aprovecha": reales + len(en_compras)})
    filas.sort(key=lambda f: (-f["aprovecha"], len(f["extra"]), f["nombre"]))
    return filas[:top_n], False


# ----------------------------------------------------------------------------
# Logica de negocio
# ----------------------------------------------------------------------------
def norm(texto):
    t = re.sub(r"[^a-z ]", "", (texto or "").lower()).strip()
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def coincide(pantry_item, ingredient):
    return len(ingredient) >= 3 and (pantry_item in ingredient or ingredient in pantry_item)


def build_recipes(terms, asumir_basicos, top_n=18):
    conteo, info = Counter(), {}
    for t in terms:
        for m in meals_by_ingredient(t):
            conteo[m["idMeal"]] += 1
            info[m["idMeal"]] = m
    pantry_norm = [norm(t) for t in terms]
    filas = []
    for meal_id, _ in conteo.most_common(top_n):
        d = meal_detail(meal_id)
        if not d:
            continue
        ings = [(d.get(f"strIngredient{k}") or "").strip() for k in range(1, 21)]
        ings = [i for i in ings if i]
        tengo, falta = [], []
        for i in ings:
            ni = norm(i)
            if (asumir_basicos and ni in BASICS) or any(coincide(p, ni) for p in pantry_norm):
                tengo.append(i)
            else:
                falta.append(i)
        pasos = len([s for s in re.split(r"\r?\n|(?<=\.)\s", d.get("strInstructions") or "")
                     if len(s.strip()) > 20])
        filas.append({
            "id": meal_id, "Receta": d["strMeal"], "Foto": d.get("strMealThumb"),
            "Categoría": d.get("strCategory"), "Cocina": d.get("strArea"),
            "Total": len(ings), "Tengo": len(tengo), "Faltan": len(falta),
            "Cobertura (%)": round(100 * len(tengo) / max(len(ings), 1)),
            "Pasos (aprox.)": pasos, "lista_falta": falta, "lista_tengo": tengo,
            "Instrucciones": d.get("strInstructions") or "",
        })
    return pd.DataFrame(filas)


def avg_grade(grades):
    nums = [GRADE_NUM[g] for g in grades if g in GRADE_NUM]
    if not nums:
        return "?"
    return "abcde"[round(sum(nums) / len(nums)) - 1]


CARD_CSS = """
<style>
.di-grid {display:grid; grid-template-columns:repeat(auto-fill, minmax(230px, 1fr)); gap:16px;}
.di-card {background:#FFFFFF; border:1px solid #DDD5C4; border-radius:12px; overflow:hidden;}
.di-card img, .di-sinfoto {width:100%; height:150px; object-fit:cover; display:block; background:#EFE9DC;}
.di-card-body {padding:12px 14px 14px;}
.di-card-meta {font-size:.75rem; color:#7A7566; text-transform:uppercase; letter-spacing:.06em; margin:0 0 4px;}
.di-card-titulo {font-weight:700; color:#2B2A24; margin:0 0 10px; line-height:1.25; min-height:2.5em;}
.di-barra {height:6px; background:#EFE9DC; border-radius:99px; overflow:hidden; margin-bottom:8px;}
.di-barra span {display:block; height:100%; background:#5B7B3A;}
.di-card-dato {font-size:.85rem; color:#5E5B50; margin:0;}
.di-card-dato b {color:#5B7B3A;}
.di-card-dato + .di-card-dato {margin-top:4px;}
.di-extra {color:#8A6A3A;}
.di-ok {background:#E4ECD9; color:#3F5A25; border-radius:99px; padding:2px 10px; font-size:.8rem; font-weight:600;}
</style>
"""


def tarjetas_html(df):
    """Tarjetas con foto, cobertura y lo que falta (top de recetas)."""
    tarjetas = []
    for _, r in df.iterrows():
        # Algunas recetas no traen foto, cocina o categoria (pandas los deja como NaN)
        foto = html.escape(r["Foto"]) if isinstance(r["Foto"], str) else ""
        img = f'<img src="{foto}/medium" alt="">' if foto else '<div class="di-sinfoto"></div>'
        origen = " · ".join(x for x in [r["Cocina"], r["Categoría"]] if isinstance(x, str) and x)
        tarjetas.append(f"""
<div class="di-card">
  {img}
  <div class="di-card-body">
    <p class="di-card-meta">{html.escape(origen)}</p>
    <p class="di-card-titulo">{html.escape(r["Receta"])}</p>
    <div class="di-barra"><span style="width:{int(r["Cobertura (%)"])}%"></span></div>
    <p class="di-card-dato"><b>Ya tienes {int(r["Cobertura (%)"])}%</b> · faltan {int(r["Faltan"])} ·
       ~{int(r["Pasos (aprox.)"])} pasos</p>
  </div>
</div>""")
    return CARD_CSS + """
<div class="di-grid">""" + "".join(tarjetas) + "</div>"


def bebidas_html(bebidas):
    def lista(items):
        return ", ".join(html.escape(i.lower()) for i in items)
    tarjetas = []
    for b in bebidas:
        lineas = []
        if b["tengo"]:
            lineas.append(f'<p class="di-card-dato"><b>Ya tienes:</b> {lista(b["tengo"])}</p>')
        if b["en_compras"]:
            lineas.append(f'<p class="di-card-dato"><b>Ya está en tu lista:</b> {lista(b["en_compras"])}</p>')
        if b["extra"]:
            lineas.append(f'<p class="di-card-dato di-extra">Comprar de más: {lista(b["extra"])}</p>')
        else:
            lineas.append('<p class="di-card-dato"><span class="di-ok">Sin compras extra</span></p>')
        foto = html.escape(b["foto"]) if isinstance(b["foto"], str) else ""
        img = f'<img src="{foto}/medium" alt="">' if foto else '<div class="di-sinfoto"></div>'
        tarjetas.append(f"""
<div class="di-card">
  {img}
  <div class="di-card-body">
    <p class="di-card-titulo">{html.escape(b["nombre"])}</p>
    {"".join(lineas)}
  </div>
</div>""")
    return CARD_CSS + '<div class="di-grid">' + "".join(tarjetas) + "</div>"


# ----------------------------------------------------------------------------
# Interfaz
# ----------------------------------------------------------------------------
st.session_state["fallas"] = set()
st.session_state["sin_resultado"] = set()

st.html(HEADER_HTML)

with st.sidebar:
    st.header("1. Tu alacena")
    elegidos = st.multiselect("Lo que ya tienes (en inglés)", SUGGESTIONS,
                              default=["chicken", "rice", "onions", "garlic"],
                              accept_new_options=True,
                              help="Elige de la lista o escribe el tuyo y presiona Enter.")
    basicos = st.checkbox("Ya tengo básicos (sal, pimienta, agua, aceite)", value=True)
    st.header("2. Preferencias")
    max_pasos = st.slider("Máximo de pasos (aprox.)", 3, 25, 12)
    sin_alcohol = st.checkbox("Bebida sin alcohol", value=True)
    st.divider()
    st.caption("Datos: TheMealDB · Open Food Facts · TheCocktailDB")

terminos = list(dict.fromkeys(e.strip().lower() for e in elegidos if e.strip()))
if not terminos:
    st.warning("Elige al menos un ingrediente de tu alacena para empezar.")
    st.stop()

with st.spinner("Buscando recetas con tu alacena..."):
    recetas = build_recipes(terminos, basicos)

if st.session_state["sin_resultado"]:
    st.caption("Sin recetas para: " + ", ".join(sorted(st.session_state["sin_resultado"])) +
               " (revisa que esté escrito en inglés, ej. 'tomatoes', 'chicken').")

if recetas.empty:
    st.warning("No encontramos recetas con esos ingredientes (o las APIs no respondieron). "
               "Prueba con otros ingredientes.")
    if st.session_state["fallas"]:
        st.error("APIs sin respuesta: " + ", ".join(sorted(st.session_state["fallas"])))
    st.stop()

recetas = recetas[recetas["Pasos (aprox.)"] <= max_pasos]
if recetas.empty:
    st.warning("Ninguna receta cumple ese máximo de pasos. Súbelo en el panel izquierdo.")
    st.stop()
# Primero las recetas con menos ingredientes por comprar y menos pasos
recetas = recetas.sort_values(["Faltan", "Pasos (aprox.)"], ascending=[True, True])
recetas = recetas.reset_index(drop=True)

tab1, tab2, tab3 = st.tabs([":material/restaurant: Recetas para ti", ":material/shopping_cart: Lista de compras y nutrición", ":material/local_bar: Bebida"])

# ---- Tab 1: recetas ---------------------------------------------------------
with tab1:
    c1, c2, c3 = st.columns(3)
    c1.metric("Recetas posibles", len(recetas))
    c2.metric("Mejor cobertura", f"{recetas['Cobertura (%)'].max()}%")
    c3.metric("Compra mínima", f"{recetas['Faltan'].min()} ingredientes")

    st.subheader("Lo que puedes cocinar hoy")
    st.caption("Ordenadas por lo que menos te falta comprar y menos pasos.")
    st.html(tarjetas_html(recetas.head(6)))

    graf = alt.Chart(recetas.head(12)).mark_bar(cornerRadiusEnd=3).encode(
        x=alt.X("Cobertura (%):Q", scale=alt.Scale(domain=[0, 100]),
                title="Ya lo tienes en casa (%)"),
        y=alt.Y("Receta:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
        color=alt.Color("Faltan:Q", scale=alt.Scale(scheme="greens", reverse=True),
                        legend=alt.Legend(title="Ingredientes que faltan")),
        tooltip=["Receta", "Cobertura (%)", "Tengo", "Faltan", "Pasos (aprox.)"],
    ).properties(height=alt.Step(30), title="¿Qué tanto de cada receta ya tienes en casa?")
    st.space("medium")
    st.altair_chart(graf, width="stretch")

    with st.expander(f"Ver las {len(recetas)} recetas en tabla"):
        st.dataframe(
            recetas[["Foto", "Receta", "Categoría", "Cocina", "Cobertura (%)", "Faltan", "Pasos (aprox.)"]],
            column_config={"Foto": st.column_config.ImageColumn(width="small"),
                           "Cobertura (%)": st.column_config.ProgressColumn(
                               min_value=0, max_value=100, format="%d%%")},
            hide_index=True, width="stretch", row_height=60)

# ---- Tab 2: plan, lista de compras y nutricion ------------------------------
with tab2:
    plan = st.multiselect("Recetas de tu plan", list(recetas["Receta"]),
                          default=list(recetas["Receta"][:1]))
    seleccion = recetas[recetas["Receta"].isin(plan)]
    if seleccion.empty:
        st.info("Elige al menos una receta para ver tu lista de compras.")
    else:
        # Ingredientes que faltan, agrupados entre todas las recetas del plan
        usos = {}
        for _, fila in seleccion.iterrows():
            for ing in fila["lista_falta"]:
                usos.setdefault(norm(ing), {"Ingrediente": ing, "Recetas": set()})["Recetas"].add(fila["Receta"])

        with st.spinner("Consultando Open Food Facts..."):
            filas = []
            for datos in usos.values():
                off = off_lookup(datos["Ingrediente"])
                filas.append({"Ingrediente": datos["Ingrediente"],
                              "Se usa en (recetas)": len(datos["Recetas"]),
                              "Nutri-Score": off["nutri"].upper(), "Eco-Score": off["eco"].upper(),
                              "kcal / 100 g": off["kcal"], "_grado": off["nutri"]})
        compras = pd.DataFrame(filas)

        m1, m2, m3 = st.columns(3)
        m1.metric("Ingredientes por comprar", len(compras))
        m2.metric("Eco-Score promedio", avg_grade(compras["Eco-Score"].str.lower()).upper()
                  if not compras.empty else "?")
        m3.metric("Nutri-Score promedio", avg_grade(compras["_grado"]).upper() if not compras.empty else "?")

        if compras.empty:
            st.success("¡Ya tienes todo para tus recetas!")
        else:
            st.subheader("Tu lista de súper")
            st.dataframe(compras.drop(columns="_grado").sort_values("Se usa en (recetas)", ascending=False),
                         hide_index=True, width="stretch")
            con_kcal = compras.dropna(subset=["kcal / 100 g"])
            if not con_kcal.empty:
                dom = list(NUTRI_COLORS)
                graf2 = alt.Chart(con_kcal).mark_bar().encode(
                    x=alt.X("kcal / 100 g:Q"), y=alt.Y("Ingrediente:N", sort="-x", title=None),
                    color=alt.Color("_grado:N", title="Nutri-Score",
                                    scale=alt.Scale(domain=dom, range=[NUTRI_COLORS[k] for k in dom])),
                    tooltip=["Ingrediente", "kcal / 100 g", "Nutri-Score", "Eco-Score"],
                ).properties(title="Calorías y Nutri-Score de lo que te falta comprar",
                             height=max(200, 28 * len(con_kcal)))
                st.altair_chart(graf2, width="stretch")
            st.caption("Valores de Open Food Facts: promedio de productos encontrados para cada ingrediente. "
                       "'?' significa que no hay dato suficiente.")

        for _, fila in seleccion.iterrows():
            with st.expander(f"{fila['Receta']} — instrucciones"):
                st.write(fila["Instrucciones"])

# ---- Tab 3: bebida ----------------------------------------------------------
with tab3:
    en_lista = [i for _, f in seleccion.iterrows() for i in f["lista_falta"]] if plan else []
    st.subheader("Algo para acompañar")
    with st.spinner("Buscando bebidas..."):
        bebidas, fallo = drinks_for_plan(terminos, en_lista, sin_alcohol, basicos)
    if fallo:
        st.info("TheCocktailDB no respondió por ahora. Las recetas y tu lista siguen funcionando; "
                "intenta de nuevo en un momento.")
    elif not bebidas:
        st.info("No hay bebidas con estos filtros. Prueba desmarcando 'Bebida sin alcohol'.")
    else:
        if bebidas[0]["aprovecha"] > 0:
            st.caption("Bebidas que aprovechan tu alacena y lo que ya vas a comprar para tus recetas, "
                       "con lo mínimo extra.")
        else:
            st.caption("Ninguna bebida usa lo que tienes o lo que vas a comprar; "
                       "estas son las que piden menos compras extra.")
        st.html(bebidas_html(bebidas))
        if basicos:
            st.caption("Agua, hielo y sal cuentan como básicos de casa.")

# ---- Estado de las APIs -----------------------------------------------------
fallas = st.session_state["fallas"]
if fallas:
    st.warning("Algunas APIs no respondieron: " + ", ".join(sorted(fallas)) +
               ". Mostramos lo que sí se pudo obtener; intenta de nuevo en un momento.")
