#!/usr/bin/env python3
"""Diagnostico do INLABS (Imprensa Nacional): faz login e tenta baixar os ZIPs da Secao 2 dos ultimos dias.

Segue o script oficial https://github.com/Imprensa-Nacional/inlabs (login em logar.php, download por dia e secao).
Credenciais: variaveis INLABS_EMAIL e INLABS_SENHA (Secrets do GitHub). Nada disso e impresso.
Nao altera nada do organograma: so imprime o que viu e guarda uma amostra pequena em amostra/.
Saida: 0 = baixou ao menos um ZIP valido | 1 = nao conseguiu | 2 = faltam os Secrets.
"""
import io, os, re, sys, zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

BASE = os.environ.get("INLABS_BASE", "https://inlabs.in.gov.br").rstrip("/")
EMAIL = os.environ.get("INLABS_EMAIL", "").strip()
SENHA = os.environ.get("INLABS_SENHA", "")
DIAS = int(os.environ.get("INLABS_DIAS", "7"))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
ORIGEM = "736372697074"          # cabecalho que os scripts oficiais enviam
SECOES = ("DO2", "DO2E")         # Secao 2 e suas edicoes extras
MCOM = "ministério das comunicações"
LOG = []


def mascarar(t):
    for seg in (SENHA, EMAIL):
        if seg and len(seg) >= 3:
            t = t.replace(seg, "***")
    return t


def p(*a):
    linha = mascarar(" ".join(str(x) for x in a))
    print(linha, flush=True)
    LOG.append(linha)


def titulo(txt):
    m = re.search(r"<title[^>]*>(.*?)</title>", txt, re.S | re.I)
    return " ".join(m.group(1).split())[:100] if m else "(sem <title>)"


def texto_curto(txt, n=260):
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", txt, flags=re.S | re.I)
    return " ".join(re.sub(r"<[^>]+>", " ", t).split())[:n]


def bloqueio(txt):
    return bool(re.search(r"requested URL was rejected|support ID", txt or "", re.I))


def hoje_br():
    return (datetime.now(timezone.utc) - timedelta(hours=3)).date()


def confere_schema(dados):
    """Mesmos campos que o leitor do robo usa (dou.ler_ato)."""
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError as e:
        return False, "XML invalido: " + str(e)[:60]
    a = raiz if raiz.tag == "article" else raiz.find(".//article")
    if a is None:
        return False, "sem <article> (raiz <%s>)" % raiz.tag
    faltam = [k for k in ("pubDate", "idMateria", "artCategory", "artType") if not a.get(k)]
    texto = a.find("body/Texto") is not None
    ident = a.find("body/Identifica") is not None
    ok = not faltam and texto and bool(re.match(r"^\d\d/\d\d/\d{4}$", a.get("pubDate", "")))
    return ok, "raiz <%s> | atributos ausentes: %s | body/Texto: %s | body/Identifica: %s | pubDate=%s" % (
        raiz.tag, faltam or "nenhum", texto, ident, a.get("pubDate"))


def analisa_zip(conteudo):
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        xmls = [n for n in z.namelist() if n.lower().endswith(".xml")]
        mcom, citam, amostra, schema = [], 0, [], []
        for n in xmls:
            dados = z.read(n)
            m = re.search(rb'artCategory="([^"]*)"', dados[:4000])
            cat = m.group(1).decode("utf-8", "replace") if m else ""
            if cat.lower().startswith(MCOM):
                mcom.append(n)
                if len(amostra) < 6:
                    amostra.append((n, dados))
            elif MCOM in dados.decode("utf-8", "ignore").lower():
                citam += 1
        for n, dados in amostra[:3]:
            schema.append((n,) + confere_schema(dados)[::-1])
        return len(xmls), len(mcom), citam, amostra, schema


def main():
    p("== INLABS: diagnostico (%s) ==" % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ"))
    p("Endereco:", BASE)
    p("Secret INLABS_EMAIL definido:", "sim" if EMAIL else "NAO", "| INLABS_SENHA definido:", "sim" if SENHA else "NAO")
    if not EMAIL or not SENHA:
        p("RESULTADO: faltam os Secrets INLABS_EMAIL e/ou INLABS_SENHA (Settings > Secrets and variables > Actions).")
        return 2
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})

    p("\n== 1) Pagina de entrada ==")
    try:
        r = s.get(BASE + "/index.php", timeout=40)
        p("HTTP %s | %s bytes | titulo: %s" % (r.status_code, len(r.content), titulo(r.text)))
        if bloqueio(r.text):
            p("RESULTADO: o INLABS BLOQUEOU o acesso (pagina 'requested URL was rejected'). Texto:", texto_curto(r.text))
            return 1
        if re.search(r"manuten", r.text, re.I):
            p("Aviso: a pagina fala em manutencao:", texto_curto(r.text, 200))
    except requests.RequestException as e:
        p("RESULTADO: nao consegui nem abrir a pagina (%s)." % type(e).__name__)
        return 1

    p("\n== 2) Login ==")
    try:
        r = s.post(BASE + "/logar.php", data={"email": EMAIL, "password": SENHA}, timeout=40,
                   headers={"Content-Type": "application/x-www-form-urlencoded", "origem": ORIGEM,
                            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
        tem = bool(s.cookies.get("inlabs_session_cookie"))
        p("HTTP %s | %s bytes | cookie de sessao recebido: %s | cookies: %s" % (
            r.status_code, len(r.content), "SIM" if tem else "NAO", sorted(c.name for c in s.cookies)))
        if bloqueio(r.text):
            p("RESULTADO: o INLABS BLOQUEOU o login (pagina 'requested URL was rejected').")
            return 1
        if not tem:
            p("Resposta do login:", texto_curto(r.text))
            p("RESULTADO: login falhou (confira e-mail e senha cadastrados no INLABS).")
            return 1
    except requests.RequestException as e:
        p("RESULTADO: erro de rede no login (%s)." % type(e).__name__)
        return 1

    p("\n== 3) Downloads da Secao 2 (ultimos %d dias) ==" % DIAS)
    validos, amostra_total, schema_total, resumo_dias = 0, [], [], []
    for k in range(DIAS):
        d = (hoje_br() - timedelta(days=k)).isoformat()
        for sec in SECOES:
            url = "%s/index.php?p=%s&dl=%s-%s.zip" % (BASE, d, d, sec)
            try:
                r = s.get(url, timeout=240, headers={"origem": ORIGEM})
            except requests.RequestException as e:
                p("%s %-5s erro de rede (%s)" % (d, sec, type(e).__name__))
                continue
            tipo = r.headers.get("Content-Type", "")
            if r.status_code != 200:
                p("%s %-5s HTTP %s (%s)" % (d, sec, r.status_code, "arquivo nao existe" if r.status_code == 404 else texto_curto(r.text, 80)))
                continue
            if bloqueio(r.text) and len(r.content) < 3000:
                p("%s %-5s BLOQUEADO pelo firewall" % (d, sec))
                continue
            try:
                n_xml, n_mcom, n_citam, amostra, schema = analisa_zip(r.content)
            except zipfile.BadZipFile:
                p("%s %-5s HTTP 200, %s bytes, %s: NAO e ZIP. Comeco: %s" % (d, sec, len(r.content), tipo, texto_curto(r.text, 120)))
                continue
            validos += 1
            p("%s %-5s ZIP VALIDO | %.1f MB | %d XMLs | do MCom: %d | citam o MCom: %d" % (
                d, sec, len(r.content) / 1e6, n_xml, n_mcom, n_citam))
            resumo_dias.append((d, sec, n_xml, n_mcom))
            if len(amostra_total) < 6:
                amostra_total.extend(amostra[: 6 - len(amostra_total)])
            if len(schema_total) < 3:
                schema_total.extend(schema)
    p("\n== 4) Formato dos XMLs (confere com o leitor do robo) ==")
    if not schema_total:
        p("(nenhum XML do MCom para conferir)")
    for n, texto, ok in schema_total:
        p("%s %s: %s" % ("OK " if ok else "DIFERENTE", n, texto))
    if amostra_total:
        os.makedirs("amostra", exist_ok=True)
        for n, dados in amostra_total:
            open(os.path.join("amostra", os.path.basename(n)), "wb").write(dados)
        p("Amostra de %d XMLs do MCom salva em amostra/ (vai no artefato)." % len(amostra_total))
    p("\nRESULTADO: %d ZIP(s) valido(s) baixado(s)." % validos if validos else "\nRESULTADO: nenhum ZIP valido baixado (veja os HTTP acima).")
    os.makedirs("amostra", exist_ok=True)
    open("amostra/relatorio.txt", "w", encoding="utf-8").write("\n".join(LOG))
    return 0 if validos else 1


if __name__ == "__main__":
    sys.exit(main())
