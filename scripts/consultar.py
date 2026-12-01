#!/usr/bin/env python3
"""Le os ZIPs do DOU baixados, acha os atos do MCom e gera a proposta de mudancas.

Uso: python consultar.py [--zips zips] [--estrutura dados/estrutura.json] [--resp data/responsaveis.json]
                         [--estado dados/estado.json] [--saida propostas] [--desde AAAA-MM-DD]
Nao altera nada do organograma: so grava propostas/pendente.json e pendente.txt (quando ha novidade).
Quando nao ha nenhuma mudanca, avanca dados/estado.json (sempre com margem) para a janela de leitura nao crescer.
Atos que o robo nao aplica sozinho (decretos de outro orgao, retificacoes, chefias sem unidade no organograma) viram
um aviso (propostas/aviso.txt) mesmo quando nao ha nenhuma troca de responsavel, uma unica vez por ato
(dados/estado.json guarda os ja avisados em "revisar_avisados").
"""
import argparse, glob, json, os, re, sys, zipfile
from datetime import date, datetime, timedelta

# Quantos dias antes do ultimo dia lido a proxima consulta recomeca. Reler e inofensivo (o mesmo ato nao vira duas mudancas)
# e da uma nova chance as edicoes extras que o firewall do INLABS recusou.
MARGEM_DIAS = 3
GUARDAR_AVISADOS_DIAS = 150   # o INLABS so guarda 4 meses: um ato mais antigo que isso nao volta a aparecer
sys.path.insert(0, os.path.dirname(__file__))
import dou


def ler_zips(pasta):
    atos, total, ultimo = {}, 0, None
    cont = {"mcom": 0, "citam": 0, "repetidos": 0, "ilegiveis": []}
    arquivos = sorted(glob.glob(os.path.join(pasta, "*.zip")))
    if not arquivos:
        sys.exit("ERRO: nenhum ZIP em %s. O download falhou." % pasta)
    for z in arquivos:
        with zipfile.ZipFile(z) as zf:
            for nome in zf.namelist():
                if not nome.lower().endswith(".xml"):
                    continue
                dados = zf.read(nome)
                total += 1
                m = re.search(rb'pubDate="(\d\d/\d\d/\d{4})"', dados[:2000])
                if m:
                    d = datetime.strptime(m.group(1).decode(), "%d/%m/%Y").date()
                    if ultimo is None or d > ultimo:
                        ultimo = d
                if "ministério das comunicações" not in dados.decode("utf-8", "ignore").lower():
                    continue
                ato = dou.ler_ato(dados)
                if not ato:
                    # um ato que fala do MCom e nao pôde ser lido pode ser uma nomeacao perdida: nao pode passar em silencio
                    cont["ilegiveis"].append("%s: %s" % (os.path.basename(z), nome))
                    continue
                if ato["id"] in atos:
                    cont["repetidos"] += 1
                atos[ato["id"]] = ato
    for ato in atos.values():
        cont["mcom" if dou.escopo(ato) in ("mcom", "vinculada") else "citam"] += 1
    return list(atos.values()), total, ultimo, cont


def avancar_estado(estado, fim):
    """Sem nenhuma mudanca pendente, empurra a data-base para frente (nunca para tras). Devolve (data, mudou)."""
    atual = datetime.strptime(estado["atualizado_ate"], "%Y-%m-%d").date()
    if fim <= atual:
        return atual, False
    estado["atualizado_ate"] = fim.isoformat()
    return fim, True


def so_novos(itens, avisados):
    """Itens (revisao / chefia sem unidade) de atos que ainda nao foram avisados, sem repetir o mesmo ato."""
    vistos, out = set(), []
    for x in itens:
        if x["id"] in avisados:
            continue
        out.append(x)
        vistos.add(x["id"])
    return out


def marcar_avisados(estado, itens, hoje):
    av = {k: v for k, v in (estado.get("revisar_avisados") or {}).items()
          if (hoje - datetime.strptime(v, "%Y-%m-%d").date()).days <= GUARDAR_AVISADOS_DIAS}
    for x in itens:
        av[x["id"]] = hoje.isoformat()
    estado["revisar_avisados"] = av


def texto_revisao(revisar, sem_unidade, ini, ultimo):
    L = ["ATOS DO DOU QUE O ROBÔ NÃO APLICA SOZINHO (NENHUMA TROCA DE RESPONSÁVEL FOI APLICADA)",
         f"Atos do DOU lidos de {dou.data_br(ini)} até {dou.data_br(ultimo)}. Este aviso não se repete para o mesmo ato.", ""]
    if revisar:
        L.append(f"PARA REVISÃO MANUAL ({len(revisar)})")
        for r in revisar:
            L.append(f"- {r['data']} | {r['titulo']} (id {r['id']}) — {r['motivo']}")
            L.append(f"    {r['trecho'][:220]}")
        L.append("")
    if sem_unidade:
        L.append(f"CHEFIAS QUE NÃO ACHARAM UNIDADE NO ORGANOGRAMA ({len(sem_unidade)})")
        for e in sem_unidade:
            L.append(f"- {e['data']} | {e['verbo']} {e['pessoa']} | {e['cargo']} {e['codigo']} (id {e['id']}) — {e['resultado']}")
        L.append("")
    L += ["O QUE FAZER",
          "Confira o ato no DOU. Se for troca de responsável de uma unidade do organograma, edite data/responsaveis.json no GitHub",
          "(a página lê sozinha). O código da unidade (ex.: setel) está em dados/estrutura.json. Exemplo de entrada, dentro de \"unidades\":",
          '  "setel": {"person": "Nome Completo", "sigla": "SETEL", "desde": "AAAA-MM-DD", "ato": "id do ato"}',
          "Se o ato não muda nada do organograma, não precisa fazer nada."]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zips", default="zips")
    ap.add_argument("--estrutura", default="dados/estrutura.json")
    ap.add_argument("--resp", default="data/responsaveis.json")
    ap.add_argument("--estado", default="dados/estado.json")
    ap.add_argument("--saida", default="propostas")
    ap.add_argument("--desde", default="")
    a = ap.parse_args()

    estado = json.load(open(a.estado, encoding="utf-8"))
    ini = datetime.strptime(a.desde or estado["atualizado_ate"], "%Y-%m-%d").date()
    nos = dou.estado_atual(dou.carregar_estrutura(a.estrutura), dou.carregar_responsaveis(a.resp))

    atos, total, ultimo, cont = ler_zips(a.zips)
    if ultimo is None:
        sys.exit("ERRO: não consegui ler a data dos atos.")
    fim = max(ini, ultimo - timedelta(days=MARGEM_DIAS))
    na_janela = [x for x in atos if x["data"] >= ini]
    ignorados = set(estado.get("ignorados", []))
    mudancas, ledger, revisar = dou.simular(nos, na_janela, ignorados)

    print(f"Atos no DOU (Seção 2): {total} | do MCom ou que citam o MCom: {len(atos)} | "
          f"na janela {dou.data_br(ini)}→{dou.data_br(ultimo)}: {len(na_janela)}")
    print(f"  Detalhe: do MCom e vinculadas: {cont['mcom']} | de outros órgãos que citam o MCom: {cont['citam']} | "
          f"repetidos (mesmo id em mais de um ZIP): {cont['repetidos']} | ilegíveis: {len(cont['ilegiveis'])}")
    for x in cont["ilegiveis"]:
        print(f"  ILEGÍVEL: {x}")
        print(f"::warning::Ato do MCom que o robô não conseguiu ler: {x}")
    sem_unidade = [e for e in ledger if e["resultado"].startswith("sem unidade")]
    avisados = estado.get("revisar_avisados") or {}
    revisar_novos, sem_unidade_novos = so_novos(revisar, avisados), so_novos(sem_unidade, avisados)
    print(f"Chefias lidas: {len(ledger)} | mudanças: {len(mudancas)} | para revisão: {len(revisar)} "
          f"(novas: {len(revisar_novos)}) | chefias sem unidade: {len(sem_unidade)} (novas: {len(sem_unidade_novos)})")

    base = estado.get("base", "")
    texto = dou.relatorio(mudancas, ledger, revisar, ini, ultimo, base)
    os.makedirs(a.saida, exist_ok=True)
    detalhe = [texto, "", "AUDITORIA — todas as chefias lidas na janela"]
    for e in ledger:
        detalhe.append(f"{e['data']} | {e['verbo']:8s} | {e['pessoa']} | {e['cargo']} {e['codigo']} | {e['no'] or '-'} | {e['resultado']}")
    open(os.path.join(a.saida, "ultima_consulta.txt"), "w", encoding="utf-8").write("\n".join(detalhe))

    novo_hash = dou.hash_mudancas(mudancas)
    antigo = {}
    pj = os.path.join(a.saida, "pendente.json")
    if os.path.exists(pj):
        antigo = json.load(open(pj, encoding="utf-8"))
    mudou = bool(mudancas) and antigo.get("hash") != novo_hash
    if mudou or (not mudancas and antigo.get("mudancas")):
        json.dump({"gerado_em": date.today().isoformat(), "janela_inicio": ini.isoformat(), "janela_fim": fim.isoformat(), "ultimo_dia_lido": ultimo.isoformat(),
                   "hash": novo_hash, "mudancas": mudancas, "revisar": revisar_novos,
                   "sem_unidade": sem_unidade_novos}, open(pj, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        open(os.path.join(a.saida, "pendente.txt"), "w", encoding="utf-8").write(texto)
    avisar_revisao = False
    sujo = False
    hoje = date.today()
    if not mudancas:
        # nada a aplicar: limpa proposta antiga e avanca a data-base
        for nome in ("pendente.json", "pendente.txt"):
            f = os.path.join(a.saida, nome)
            if os.path.exists(f):
                os.remove(f)
        antes = datetime.strptime(estado["atualizado_ate"], "%Y-%m-%d").date()
        novo, andou = avancar_estado(estado, fim)
        if andou:
            sujo = True
            print(f"Data-base avançada: {dou.data_br(antes)} → {dou.data_br(novo)} "
                  f"(a próxima consulta recomeça com {MARGEM_DIAS} dias de margem).")
        if revisar_novos or sem_unidade_novos:
            # sem troca para aplicar, mas ha atos para conferir: o aviso sai sozinho (uma vez por ato)
            open(os.path.join(a.saida, "aviso.txt"), "w", encoding="utf-8").write(texto_revisao(revisar_novos, sem_unidade_novos, ini, ultimo))
            marcar_avisados(estado, revisar_novos + sem_unidade_novos, hoje)
            avisar_revisao, sujo = True, True
            print(f"Aviso de revisão gerado: {len(revisar_novos)} ato(s) para revisar, {len(sem_unidade_novos)} chefia(s) sem unidade.")
    elif mudou and (revisar_novos or sem_unidade_novos):
        # a Issue de "responsaveis atualizados" (aplicar.py) ja leva esses itens: marca como avisados
        marcar_avisados(estado, revisar_novos + sem_unidade_novos, hoje)
        sujo = True
    if sujo:
        json.dump(estado, open(a.estado, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    saida = os.environ.get("GITHUB_OUTPUT")
    if saida:
        with open(saida, "a") as f:
            f.write(f"mudou={'true' if mudou else 'false'}\nqtd={len(mudancas)}\n"
                    f"revisar_novo={'true' if avisar_revisao else 'false'}\n"
                    f"qtd_revisar={len({x['id'] for x in revisar_novos + sem_unidade_novos}) if avisar_revisao else 0}\n")
    print("Novidade a notificar." if mudou else "Sem novidade desde a última consulta.")


if __name__ == "__main__":
    main()
