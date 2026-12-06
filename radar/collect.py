#!/usr/bin/env python3
"""Radar de Oportunidades Playground: recolha directa das fontes gratuitas.

Lê o World Bank (API de avisos), o portal da UFSA (concursos abertos), o UNGM
(avisos activos para Moçambique) e a secção de concursos do Diário Económico,
e escreve uma lista única em JSON.
Não filtra por relevância com rigor: marca apenas os candidatos por palavras-chave.
A triagem fina é feita depois, por quem lê o resultado.

Uso: python3 radar/collect.py [ficheiro_saida.json] [dias]
"""
import html
import json
import re
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests

UA = {"User-Agent": "Mozilla/5.0 (radar de concursos)"}
TIMEOUT = 45

# Palavras que sugerem trabalho nas áreas da Playground (PT e EN).
KEYWORDS = re.compile(
    r"comunica|communic|marketing|publicid|advertis|evento|event |events|confer[eê]nc|"
    r"semin[aá]rio|workshop|feira|stand|cerim[oó]nia|audiovis|v[ií]deo|document[aá]r|"
    r"multim[ií]dia|multimedia|film|fotograf|spot|r[aá]dio|televis|media|imprensa|press|"
    r"campanha|campaign|sensibiliz|awareness|divulga|outreach|visibil|branding|marca|"
    r"design|website|p[aá]gina web|redes sociais|social media|digital content|conte[uú]do|"
    r"stakeholder|engagement|engajamento|mobiliza|C4D|SBCC|behaviou?r|rela[cç][oõ]es p[uú]blicas|"
    r"public relations|monitoria de m|media monitoring|clipping|estrat[eé]gia de comunica|"
    r"citizen|cidad[aã]o|public information|knowledge management|storytelling",
    re.I,
)
# Ruído frequente que partilha palavras com o filtro acima.
NOISE = re.compile(
    r"recarga|telecomunica[cç][oõ]es|equipamento|g[eé]neros|combust|mobili[aá]rio|"
    r"material de escrit|pneus|viatura|medicament|constru[cç][aã]o|reabilita|empreitada|"
    r"works|supply and delivery|fornecimento de (?!servi)",
    re.I,
)


def clean(text):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or ""))).strip()


def world_bank(days):
    url = "https://search.worldbank.org/api/v2/procnotices"
    base = {"format": "json", "rows": 150, "srt": "noticedate", "order": "desc"}
    notices = {}
    # Duas pesquisas: por país do projecto e por país do contacto. A segunda apanha
    # projectos regionais (ex.: "Southwest Indian Ocean") executados em Moçambique,
    # que a primeira não devolve.
    for extra in ({"project_ctry_name_exact": "Mozambique"}, {"contact_ctry_name": "Mozambique"}):
        data = requests.get(url, params={**base, **extra}, headers=UA, timeout=TIMEOUT).json()
        for n in data.get("procnotices", []):
            notices[n["id"]] = n
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for n in notices.values():
        if n.get("notice_type") == "Contract Award":
            continue
        try:
            published = datetime.strptime(n["noticedate"], "%d-%b-%Y").replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            published = None
        if published and published < cutoff:
            continue
        text = clean(n.get("notice_text"))
        out.append(
            {
                "source": "World Bank",
                "id": "wb-" + n["id"],
                "title": n.get("bid_description"),
                "entity": n.get("contact_organization"),
                "project": n.get("project_name"),
                "type": n.get("notice_type"),
                "method": n.get("procurement_method_name"),
                "reference": n.get("bid_reference_no"),
                "published": published.date().isoformat() if published else None,
                # O prazo da API nem sempre coincide com o do texto: confirmar no texto.
                "deadline": (n.get("submission_deadline_date") or "")[:10] or None,
                "deadline_time": n.get("submission_deadline_time"),
                "value": None,
                "url": "https://projects.worldbank.org/en/projects-operations/procurement-detail/" + n["id"],
                "contact": n.get("contact_email"),
                "text": text[:4000],
            }
        )
    return out


def ufsa():
    base = "https://www.ufsa.gov.mz/"
    page = requests.get(
        base + "query/Busca_concurso1.php",
        params={"dado": "", "dt": ""},
        headers={**UA, "Referer": base + "concursos.php"},
        timeout=TIMEOUT,
    )
    page.encoding = "utf-8"
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page.text, re.S):
        cells = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        href = re.findall(r"href='([^']+)'", row)
        if len(cells) < 6 or not href:
            continue
        ref = urllib.parse.parse_qs(urllib.parse.urlparse(href[0]).query).get("referencia", [""])[0]
        modality, _, _ = cells[0].partition(":")
        klass, _, obj = cells[1].partition(":")
        deadline = cells[5].split(" ")
        out.append(
            {
                "source": "UFSA",
                "id": "ufsa-" + re.sub(r"[^A-Za-z0-9]+", "-", ref).strip("-"),
                "title": obj.strip(),
                "entity": cells[2],
                "province": cells[3],
                "type": modality.strip(),
                "class": klass.strip(),
                "reference": ref,
                "published": cells[4],
                "deadline": deadline[0] if deadline else None,
                "deadline_time": deadline[1] if len(deadline) > 1 else None,
                "value": None,
                "url": base + "concurso_detalhes.php?referencia=" + urllib.parse.quote(ref, safe="/"),
            }
        )
    return out


def ufsa_detail(item):
    """Acrescenta valor estimado, modalidade e local de entrega a um concurso da UFSA."""
    page = requests.get(item["url"], headers=UA, timeout=TIMEOUT)
    page.encoding = "utf-8"
    text = clean(page.text)
    start = text.find("Nº do Concurso")
    text = text[start : start + 1500] if start >= 0 else ""
    value = re.search(r"Valor Estimado:\s*([\d.]+)", text)
    currency = re.search(r"Moeda:\s*(\w+)", text)
    if value and float(value.group(1)) > 0:
        item["value"] = f"{float(value.group(1)):,.0f} {currency.group(1) if currency else ''}".strip()
    criterion = re.search(r"Criterio de Adjudicacao:\s*(.*?)\s*Data de Lancamento", text)
    item["criterion"] = criterion.group(1) if criterion else None
    place = re.search(r"Entrega de Propostas:\s*(.*?)\s*Data de Abertura", text)
    item["delivery"] = place.group(1) if place else None
    item["text"] = text
    return item


def ungm():
    session = requests.Session()
    session.headers.update(UA)
    home = session.get("https://www.ungm.org/Public/Notice", timeout=TIMEOUT)
    token = re.search(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"', home.text).group(1)
    country = re.search(r'<option value="(\d+)"[^>]*>\s*Mozambique', home.text)
    body = {
        "PageIndex": 0, "PageSize": 15, "Title": "", "Description": "", "Reference": "",
        "PublishedFrom": "", "PublishedTo": "", "DeadlineFrom": "", "DeadlineTo": "",
        "Countries": [int(country.group(1)) if country else 2432],
        "Agencies": [], "UNSPSCs": [], "NoticeTypes": [],
        "SortField": "DatePublished", "SortAscending": False, "isPicker": False,
        "IsSustainable": False, "IsActive": True, "NoticeDisplayType": None,
        "NoticeSearchTotalLabelId": "noticeSearchTotal", "TypeOfCompetitions": [],
    }
    headers = {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.ungm.org/Public/Notice",
        "RequestVerificationToken": token,
    }
    out = []
    for page in range(12):
        body["PageIndex"] = page
        res = session.post(
            "https://www.ungm.org/Public/Notice/Search", data=json.dumps(body), headers=headers, timeout=TIMEOUT
        )
        blocks = re.split(r'(?=<div[^>]*data-noticeid=")', res.text)[1:]
        if not blocks:
            break
        for block in blocks:
            notice_id = re.search(r'data-noticeid="(\d+)"', block).group(1)
            parts = [p.strip() for p in html.unescape(re.sub(r"<[^>]+>", "|", block)).split("|") if p.strip()]
            parts = [p for p in parts if "procurement opportunit" not in p and p not in ("Subscribe to", "UNGM Pro", "Open in a new window")]
            dates = [p for p in parts if re.match(r"\d{2}-[A-Za-z]{3}-\d{4}", p)]
            rest = [p for p in parts[1:] if p not in dates and not re.match(r"^[\d.]+$|^\(GMT", p)]
            out.append(
                {
                    "source": "UNGM",
                    "id": "ungm-" + notice_id,
                    "title": parts[0] if parts else None,
                    "entity": rest[0] if rest else None,
                    "type": rest[1] if len(rest) > 1 else None,
                    "reference": rest[2] if len(rest) > 2 else None,
                    "published": dates[1][:11] if len(dates) > 1 else None,
                    "deadline": re.sub(r"\s+", " ", dates[0]) if dates else None,
                    "value": None,
                    "url": "https://www.ungm.org/Public/Notice/" + notice_id,
                }
            )
    return out


def diario_economico(days):
    """Secção de concursos do Diário Económico: apanha empresas, doadores e Estado.

    É a única fonte gratuita encontrada com EOI de empresas (Sasol, Mozambique LNG, HCB)
    e com etiqueta de sector. Os campos vêm do corpo do artigo, por isso o prazo
    deve ser confirmado no documento original antes de se agir.
    """
    api = "https://www.diarioeconomico.co.mz/wp-json/wp/v2/"
    category = requests.get(api + "categories", params={"slug": "concursos-publicos"}, headers=UA, timeout=TIMEOUT).json()[0]["id"]
    areas = {
        a["id"]: a["name"]
        for a in requests.get(api + "tender_area", params={"per_page": 100}, headers=UA, timeout=TIMEOUT).json()
    }
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00")
    out = []
    for page in range(1, 11):
        res = requests.get(
            api + "posts",
            params={
                "categories": category, "per_page": 100, "page": page, "after": after,
                "_fields": "id,date,link,title,tender_area,content",
            },
            headers=UA,
            timeout=TIMEOUT,
        )
        if res.status_code != 200:
            break
        posts = res.json()
        if not posts:
            break
        for post in posts:
            text = clean(post["content"]["rendered"])

            def field(label, nxt):
                m = re.search(label + r":\s*(.*?)\s*(?:" + nxt + r"):", text)
                return m.group(1).strip() if m else None

            deadline = re.search(r"Prazo:\s*(.*?)\s*(?:Fonte:|Documento|$)", text)
            sector = [html.unescape(areas.get(i, "")) for i in post.get("tender_area", [])]
            out.append(
                {
                    "source": "Diário Económico",
                    "id": "de-" + str(post["id"]),
                    "title": clean(post["title"]["rendered"]),
                    "entity": field("Entidade", "Referência|Sector"),
                    "reference": field("Referência", "Sector|Local"),
                    "sector": ", ".join(s for s in sector if s),
                    "type": field("Procedimento", "Publicado|Contacto|Prazo"),
                    "contact": field("Contacto", "Prazo|Fonte"),
                    "published": post["date"][:10],
                    "deadline": deadline.group(1).strip() if deadline else None,
                    "value": None,
                    "url": post["link"],
                    "text": text[:1500],
                    "sector_match": "Comunicação e Marketing" in sector,
                }
            )
        if len(posts) < 100:
            break
    return out


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "radar_raw.json"
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 35
    result = {"generated": datetime.now(timezone.utc).isoformat(), "items": [], "failed": []}
    sources = (
        ("World Bank", lambda: world_bank(days)),
        ("UFSA", ufsa),
        ("UNGM", ungm),
        ("Diário Económico", lambda: diario_economico(days)),
    )
    for name, fn in sources:
        try:
            items = fn()
        except Exception as exc:  # uma fonte que falha não pode parar as outras
            result["failed"].append({"source": name, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        for item in items:
            haystack = " ".join(str(item.get(k) or "") for k in ("title", "project"))
            item["candidate"] = bool(item.get("sector_match")) or (
                bool(KEYWORDS.search(haystack)) and not NOISE.search(item.get("title") or "")
            )
            if item["candidate"] and item["source"] == "UFSA":
                try:
                    ufsa_detail(item)
                except Exception:
                    pass
        result["items"].extend(items)
        print(f"{name}: {len(items)} avisos, {sum(i['candidate'] for i in items)} candidatos", file=sys.stderr)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    for item in result["items"]:
        if item["candidate"]:
            print(f"[{item['source']}] {item.get('deadline')} | {item.get('title')} | {item.get('entity')} | {item.get('value') or ''} | {item['url']}")
    for failure in result["failed"]:
        print(f"FALHOU {failure['source']}: {failure['error']}", file=sys.stderr)


if __name__ == "__main__":
    main()
