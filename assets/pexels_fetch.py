#!/usr/bin/env python3
"""
Descarga y optimiza las fotos de Mérida / Yucatán para los guides Lohr Collection
desde Pexels (https://www.pexels.com). Licencia Pexels: uso libre, comercial, sin
atribución obligatoria y permite auto-hospedar copias optimizadas.

Uso:
    pip install Pillow
    python3 assets/pexels_fetch.py                 # platos + atracciones (fetch=true)
    python3 assets/pexels_fetch.py --restaurants   # incluye fotos representativas de restaurantes
    python3 assets/pexels_fetch.py --only chichen-itza uxmal
    python3 assets/pexels_fetch.py --force         # re-descarga aunque exista

Autenticación:
    - En la nube: el proxy inyecta la API key guardada para api.pexels.com. El script
      manda un header Authorization "placeholder" que el proxy reemplaza.
    - En local: exporta tu key  ->  export PEXELS_API_KEY=xxxxxxxx

Requiere red hacia api.pexels.com y images.pexels.com.
Genera assets/<slug>.jpg y actualiza assets/CREDITS.md con el crédito del fotógrafo.
"""
import argparse, json, os, time, urllib.parse, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "photos.manifest.json")
SEARCH = "https://api.pexels.com/v1/search"
UA = "LohrCollectionGuide/1.0 (guest guide; +https://github.com/avalenzuela-eng/ENCUESTAS)"
# En la nube el proxy reemplaza este valor por la key real guardada para api.pexels.com.
API_KEY = os.environ.get("PEXELS_API_KEY", "proxy-injected-placeholder")


def _req(url, timeout=60, auth=False):
    headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if auth:
        headers["Authorization"] = API_KEY
    return urllib.request.urlopen(
        urllib.request.Request(url, headers=headers), timeout=timeout
    )


def search(query, per_page=15, _tries=4):
    url = SEARCH + "?" + urllib.parse.urlencode(
        {"query": query, "per_page": per_page, "orientation": "landscape"}
    )
    delay = 3
    for i in range(_tries):
        try:
            with _req(url, timeout=45, auth=True) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < _tries - 1:
                time.sleep(delay); delay = min(delay * 2, 30); continue
            if e.code in (401, 403):
                raise SystemExit(
                    "Pexels rechazó la API key (HTTP %s). En la nube: guarda la key "
                    "para api.pexels.com con prefijo/esquema 'None' (Pexels usa la key "
                    "cruda en Authorization). En local: export PEXELS_API_KEY=..." % e.code
                )
            raise
    raise RuntimeError("agotados los reintentos de búsqueda")


def best_photo(data):
    """Devuelve el mejor candidato horizontal y grande, o None."""
    photos = (data or {}).get("photos") or []
    cands = []
    for p in photos:
        w, h = p.get("width", 0), p.get("height", 0)
        if w < 1200:
            continue
        landscape = 1 if w >= h else 0
        cands.append({
            "score": landscape * 1_000_000 + min(w, 6000),
            "src": (p.get("src") or {}).get("large2x") or (p.get("src") or {}).get("original"),
            "w": w, "h": h,
            "author": p.get("photographer", "Pexels"),
            "author_url": p.get("photographer_url", ""),
            "page": p.get("url", ""),
            "id": p.get("id"),
        })
    if not cands:
        return None
    cands.sort(key=lambda c: c["score"], reverse=True)
    return cands[0]


def optimize(src_bytes, dest, max_width, quality):
    from PIL import Image, ImageOps
    import io
    im = Image.open(io.BytesIO(src_bytes))
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    if im.width > max_width:
        h = round(im.height * max_width / im.width)
        im = im.resize((max_width, h), Image.LANCZOS)
    im.save(dest, "JPEG", quality=quality, optimize=True, progressive=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--restaurants", action="store_true")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    cfg = json.load(open(MANIFEST, encoding="utf-8"))
    opt = cfg["optimize"]
    items = cfg["items"]

    if args.only:
        items = [i for i in items if i["slug"] in set(args.only)]
    else:
        items = [i for i in items if i.get("fetch") or (args.restaurants and i.get("type") == "resto")]

    credits, ok, skip, fail = [], 0, 0, 0
    for it in items:
        slug, name = it["slug"], it["name"]
        q = it.get("pexels_q") or it["q"]
        dest = os.path.join(HERE, slug + ".jpg")
        if os.path.exists(dest) and not args.force:
            print(f"= {slug}: ya existe, skip"); skip += 1; continue
        print(f'· {slug}: buscando "{q}" …')
        try:
            info = best_photo(search(q))
        except SystemExit:
            raise
        except Exception as e:
            print(f"    ! error búsqueda: {e}"); fail += 1; time.sleep(1); continue
        if not info or not info["src"]:
            print(f"    ✗ sin candidato para {name}"); fail += 1; time.sleep(1); continue

        data, err = None, None
        for attempt in range(3):
            try:
                with _req(info["src"], timeout=120) as r:
                    data = r.read()
                break
            except urllib.error.HTTPError as e:
                err = e
                if e.code == 429:
                    time.sleep(5 * (attempt + 1)); continue
                break
            except Exception as e:
                err = e; break
        if not data:
            print(f"    ✗ error descargando: {err}"); fail += 1; time.sleep(1); continue
        try:
            optimize(data, dest, opt["max_width"], opt["quality"])
            kb = os.path.getsize(dest) // 1024
            print(f"    ✓ {name} · {info['w']}x{info['h']} · © {info['author']} → {kb} KB")
            credits.append({**it, **info}); ok += 1
        except Exception as e:
            print(f"    ✗ error optimizando: {e}"); fail += 1
        time.sleep(0.6)

    write_credits(credits)
    print(f"\nListo. ok={ok} skip={skip} fail={fail}")
    if fail:
        print("Reintenta los que fallaron con --only <slug> o ajusta 'q'/'pexels_q' en photos.manifest.json")


def write_credits(new_rows):
    jpath = os.path.join(HERE, "credits.json")
    data = {}
    if os.path.exists(jpath):
        try:
            data = json.load(open(jpath, encoding="utf-8"))
        except Exception:
            data = {}
    for r in new_rows:
        data[r["slug"]] = {
            "name": r["name"], "author": r["author"],
            "license": "Pexels License", "file": f"pexels-{r.get('id','')}",
            "descurl": r.get("page", ""),
        }
    json.dump(data, open(jpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    lines = [
        "# Créditos de fotos — Lohr Collection",
        "",
        "Las fotos de Mérida / Yucatán provienen de **Pexels** (https://www.pexels.com)",
        "bajo la **Pexels License** (uso libre y comercial, sin atribución obligatoria).",
        "Se incluye el crédito al fotógrafo como cortesía. Generado por `assets/pexels_fetch.py`.",
        "",
        "| slug | lugar / plato | fotógrafo | licencia | foto |",
        "| --- | --- | --- | --- | --- |",
    ]
    for slug in sorted(data):
        d = data[slug]
        link = f"[{d['file']}]({d['descurl']})" if d.get("descurl") else d.get("file", "")
        lines.append(f"| `{slug}` | {d['name']} | {d['author']} | {d['license']} | {link} |")
    open(os.path.join(HERE, "CREDITS.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"CREDITS.md actualizado ({len(data)} entradas)")


if __name__ == "__main__":
    main()
