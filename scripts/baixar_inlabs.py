#!/usr/bin/env python3
"""Baixa do INLABS (Imprensa Nacional) os ZIPs da Secao 2 do DOU, dia a dia, e grava em zips/.

Baixa DO2 (edicao do dia) e DO2E (edicao extra) de cada dia, desde a data do dados/estado.json ate hoje.
Segue o script oficial https://github.com/Imprensa-Nacional/inlabs (login em logar.php, download por dia e secao).
Credenciais: variaveis INLABS_EMAIL e INLABS_SENHA (Secrets do GitHub). Nunca sao impressas.

Uso: python baixar_inlabs.py [--desde AAAA-MM-DD] [--ate AAAA-MM-DD] [--estado dados/estado.json] [--saida zips]
Saida: 0 = ok | 1 = falha (login, nenhum ZIP, ou a Secao 2 de um dia util nao baixou) | 2 = faltam os Secrets.
Se a edicao principal de um DIA UTIL ANTERIOR a hoje falhar, o script termina com erro: assim o estado nao avanca e o dia
nao se perde (a proxima execucao tenta de novo). Falha so na edicao extra, ou so na edicao de HOJE (que o INLABS pode
ainda nao ter publicado), vira aviso: o dia sera lido na proxima execucao, pela margem de dias do consultar.py.
"""
import argparse, io, json, os, re, sys, time, zipfile
from datetime import date, datetime, timedelta, timezone

import requests

BASE = os.environ.get("INLABS_BASE", "https://inlabs.in.gov.br").rstrip("/")
EMAIL = os.environ.get("INLABS_EMAIL", "").strip()
SENHA = os.environ.get("INLABS_SENHA", "")
PAUSA = float(os.environ.get("INLABS_PAUSA", "1"))      # pausa entre pedidos (educacao com o servidor)
ESPERA = float(os.environ.get("INLABS_ESPERA", "1"))    # multiplicador das esperas entre tentativas
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
ORIGEM = "736372697074"        # cabecalho que os scripts oficiais enviam
SECOES = ("DO2", "DO2E")       # Secao 2 (atos de pessoal) e a edicao extra
JANELA_MAX = 120               # o INLABS guarda os ultimos 4 meses
TENTATIVAS = 3
MCOM = "ministério das comunicações"


def mascarar(t):
    for seg in (SENHA, EMAIL):
        if seg and len(seg) >= 3:
            t = t.replace(seg, "***")
    return t


def p(*a):
    print(mascarar(" ".join(str(x) for x in a)), flush=True)


def aviso(msg):
    print("::warning::" + mascarar(msg), flush=True)


def hoje_br():
    return (datetime.now(timezone.utc) - timedelta(hours=3)).date()


def texto_curto(txt, n=160):
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", txt or "", flags=re.S | re.I)
    return " ".join(re.sub(r"<[^>]+>", " ", t).split())[:n]


def eh_waf(txt):
    return bool(re.search(r"requested URL was rejected|support ID", txt or "", re.I))


def classificar(r):
    """(tipo, detalhe): zip | ausente | sessao | erro."""
    if r.status_code == 404:
        return "ausente", "404"
    if r.status_code != 200:
        return "erro", "HTTP %s" % r.status_code
    c = r.content
    if zipfile.is_zipfile(io.BytesIO(c)):
        try:
            with zipfile.ZipFile(io.BytesIO(c)) as z:
                if z.testzip() is None:
                    return "zip", ""
        except zipfile.BadZipFile:
            pass
        return "erro", "ZIP corrompido"
    txt = r.text
    if eh_waf(txt):
        return "erro", "bloqueado pelo firewall"
    if "Registrar" in txt and "Repita a senha" in txt:
        return "sessao", "sessao expirou (voltou a tela de login)"
    return "ausente", "sem arquivo (pagina do portal)"


def login(s):
    s.cookies.clear()
    for i in range(TENTATIVAS):
        try:
            s.get(BASE + "/index.php", timeout=40)
            r = s.post(BASE + "/logar.php", data={"email": EMAIL, "password": SENHA}, timeout=40,
                       headers={"Content-Type": "application/x-www-form-urlencoded", "origem": ORIGEM,
                                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
            if s.cookies.get("inlabs_session_cookie"):
                return True
            if not eh_waf(r.text):
                p("Login recusado pelo INLABS (confira o e-mail e a senha nos Secrets). Resposta:", texto_curto(r.text))
                return False
            p("Login: firewall rejeitou a tentativa %d de %d." % (i + 1, TENTATIVAS))
        except requests.RequestException as e:
            p("Login: erro de rede (%s), tentativa %d de %d." % (type(e).__name__, i + 1, TENTATIVAS))
        if i < TENTATIVAS - 1:
            time.sleep(ESPERA * (5, 15)[i])
    return False


def buscar(s, dia, sec):
    """Devolve ('zip', bytes) | ('ausente', motivo) | ('erro', motivo). Repete em caso de erro."""
    url = "%s/index.php?p=%s&dl=%s-%s.zip" % (BASE, dia, dia, sec)
    ultimo = "sem resposta"
    for i in range(TENTATIVAS):
        try:
            r = s.get(url, timeout=180, headers={"origem": ORIGEM})
            tipo, det = classificar(r)
            if tipo == "zip":
                return "zip", r.content
            if tipo == "ausente":
                return "ausente", det
            ultimo = det
            if tipo == "sessao" and not login(s):
                return "erro", "nao consegui entrar de novo no INLABS"
        except requests.RequestException as e:
            ultimo = type(e).__name__
        if i < TENTATIVAS - 1:
            time.sleep(ESPERA * (4, 12)[i])
    return "erro", ultimo


def conta(conteudo):
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        xmls = [n for n in z.namelist() if n.lower().endswith(".xml")]
        mcom = 0
        for n in xmls:
            m = re.search(rb'artCategory="([^"]*)"', z.read(n)[:4000])
            if m and m.group(1).decode("utf-8", "replace").lower().startswith(MCOM):
                mcom += 1
    return len(xmls), mcom


def inicio(args, ate):
    if args.desde:
        return date.fromisoformat(args.desde), "--desde"
    try:
        est = json.load(open(args.estado, encoding="utf-8"))
        return date.fromisoformat(est["atualizado_ate"]), args.estado
    except (OSError, ValueError, KeyError):
        return ate - timedelta(days=7), "padrao de 7 dias (nao achei %s)" % args.estado


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desde", default="")
    ap.add_argument("--ate", default="")
    ap.add_argument("--estado", default="dados/estado.json")
    ap.add_argument("--saida", default="zips")
    args = ap.parse_args()

    if not EMAIL or not SENHA:
        p("ERRO: faltam os Secrets INLABS_EMAIL e/ou INLABS_SENHA (Settings > Secrets and variables > Actions).")
        return 2
    ate = date.fromisoformat(args.ate) if args.ate else hoje_br()
    desde, origem = inicio(args, ate)
    if desde > ate:
        desde = ate
    if (ate - desde).days > JANELA_MAX:
        p("AVISO: %s esta a mais de %d dias; o INLABS guarda so os ultimos 4 meses. Comecando em %s." % (
            desde, JANELA_MAX, ate - timedelta(days=JANELA_MAX)))
        desde = ate - timedelta(days=JANELA_MAX)
    dias = (ate - desde).days + 1
    p("INLABS: baixando a Secao 2 de %s ate %s (%d dias; inicio vindo de %s)." % (desde, ate, dias, origem))

    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
    if not login(s):
        p("ERRO: nao consegui entrar no INLABS.")
        return 1
    p("Login ok.")
    os.makedirs(args.saida, exist_ok=True)

    validos, ausentes, fatais, avisos = 0, 0, [], []
    for k in range(dias):
        dia = desde + timedelta(days=k)
        iso, util = dia.isoformat(), dia.weekday() < 5
        for sec in SECOES:
            tipo, dado = buscar(s, iso, sec)
            if PAUSA:
                time.sleep(PAUSA)
            if tipo == "zip":
                n_xml, n_mcom = conta(dado)
                open(os.path.join(args.saida, "S02_%s_%s.zip" % (iso, sec)), "wb").write(dado)
                validos += 1
                p("%s %-5s ZIP | %.1f MB | %d XMLs | do MCom: %d" % (iso, sec, len(dado) / 1e6, n_xml, n_mcom))
            elif tipo == "ausente":
                ausentes += 1
                if sec == "DO2" and util:
                    p("%s %-5s sem arquivo (feriado, ou ainda nao publicado)" % (iso, sec))
            elif sec == "DO2" and util and dia != ate:
                fatais.append(iso)
                p("%s %-5s ERRO: %s" % (iso, sec, dado))
            elif sec == "DO2" and util:
                # hoje: o INLABS pode ainda nao ter publicado o dia (ou o firewall recusou). Nao derruba a consulta.
                avisos.append("%s %s: %s" % (iso, sec, dado))
                p("%s %-5s aviso: %s (e o dia de hoje; sera lido na proxima execucao)" % (iso, sec, dado))
                aviso("INLABS: a edicao de hoje (%s) ainda nao baixou (%s). Os dias anteriores foram lidos; ela sera tentada de novo na proxima execucao." % (iso, dado))
            else:
                avisos.append("%s %s: %s" % (iso, sec, dado))
                p("%s %-5s aviso: %s" % (iso, sec, dado))
                aviso("INLABS: nao consegui baixar %s %s (%s)." % (iso, sec, dado))
    p("\nZIPs baixados: %d | consultas sem arquivo (fins de semana e dias sem extra): %d | avisos: %d" % (validos, ausentes, len(avisos)))
    if fatais:
        p("ERRO: a Secao 2 destes dias uteis nao baixou: %s. A consulta para aqui; o estado nao avanca e a proxima execucao tenta de novo." % ", ".join(fatais))
        return 1
    if not validos:
        p("ERRO: nenhum ZIP valido baixado.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

