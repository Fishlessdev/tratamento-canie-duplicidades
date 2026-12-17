"""Deduplicação complementar por códigos técnicos normalizados."""
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
from math import asin, cos, isfinite, radians, sin, sqrt
import re
import unicodedata

import pandas as pd


TIPOS = {
    **dict.fromkeys(("CAVERNA", "CAVIDADE", "GRUTA", "FURNA", "LAPA", "TOCA"), "cavidade"),
    "ABRIGO": "abrigo",
    "ABISMO": "abismo",
}
TIPO_INICIAL = re.compile(r"^(" + "|".join(TIPOS) + r")\b[\s.:_-]*", re.IGNORECASE)
CODIGO = re.compile(r"([A-Z]{1,6}(?:\d{1,2}[ _-]*[A-Z]{1,4})?)[ _.-]*(\d{1,5})([ _-]?[A-Z]{1,2})?")
PARTES = re.compile(r"\(([^()]*)\)")
STATUS_REMOVIDO = {"duplicado_remover", "duplicado_remover_manual"}


@lru_cache(maxsize=None)
def ler_codigo(nome):
    """Retorna código principal, códigos adicionais e tipo declarado nos nomes."""
    nome = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    principal = PARTES.sub("", nome)
    partes = [principal, *PARTES.findall(nome)]
    codigos = []
    tipos = set()
    for parte in partes:
        parte = parte.strip()
        tipo = TIPO_INICIAL.match(parte)
        if tipo:
            tipos.add(TIPOS[tipo[1].upper()])
            parte = parte[tipo.end():]
        m = CODIGO.fullmatch(parte)
        if not m:
            codigos.append(None)
            continue
        prefixo = re.sub(r"[ _-]+", "", m[1])
        if prefixo in TIPOS or prefixo in {"I", "V", "X", "KM", "N"}:
            codigos.append(None)
            continue
        codigos.append((prefixo, int(m[2]), (m[3] or "").strip(" _-")))
    # Um alias em prosa requer revisão. Um alias constituído só por código
    # pode corroborar a chave, mas não substitui um código principal diferente.
    so_codigos = all(codigo is not None for codigo in codigos)
    return codigos[0], frozenset(c for c in codigos if c is not None), tipos, so_codigos


def distancia(a, b):
    lat_a, lon_a, lat_b, lon_b = map(
        radians, (a.latitude_num, a.longitude_num, b.latitude_num, b.longitude_num)
    )
    h = sin((lat_b-lat_a)/2)**2 + cos(lat_a)*cos(lat_b)*sin((lon_b-lon_a)/2)**2
    return 12_742_000 * asin(sqrt(min(1, h)))


def medidas_do_registro(valores):
    medidas = {}
    for coluna, valor in valores.items():
        if pd.isna(valor) or str(valor).strip() in {"", "-"}:
            continue
        try:
            medida = float(str(valor).strip().replace(",", "."))
        except ValueError:
            medidas[coluna] = str(valor).strip()
        else:
            if isfinite(medida) and medida != 0:
                medidas[coluna] = medida
    return medidas


def analisar_codigos(df, medidas, confirmados=(), vetados=()):
    """Recebe a base anotada pelo fluxo anterior e audita as fusões propostas."""
    base = df[~df["status_tratamento"].isin(STATUS_REMOVIDO)]
    medidas = {chave: df[coluna] for chave, coluna in medidas.items()}
    por_canie = defaultdict(list)
    por_codigo = defaultdict(list)
    leitura = {}
    registros = {}
    for row in base.itertuples():
        por_canie[row.canie_txt].append(row.Index)
        if not all(pd.notna(x) and isfinite(x) for x in (row.latitude_num, row.longitude_num)):
            continue
        if abs(row.latitude_num) > 90 or abs(row.longitude_num) > 180:
            continue
        registros[row.Index] = row
        leitura[row.Index] = ler_codigo(str(row.nome_original_preservado))
        if row.uf_txt and row.municipio_txt:
            for codigo in leitura[row.Index][1]:
                por_codigo[row.uf_txt, row.municipio_txt, codigo].append(row.Index)

    candidatos = {}
    vizinhos = defaultdict(set)
    for ids in por_codigo.values():
        for i, j in combinations(ids, 2):
            chave = tuple(sorted((i, j)))
            if chave in candidatos:
                continue
            d = distancia(registros[i], registros[j])
            if d <= 100:
                vizinhos[i].add(j)
                vizinhos[j].add(i)
                candidatos[chave] = d

    manuais = set()
    for a, b in confirmados:
        lado_a, lado_b = por_canie[a], por_canie[b]
        if not lado_a or not lado_b:
            continue
        if a == b or len(lado_a) != 1 or len(lado_b) != 1:
            raise ValueError(f"Par confirmado não identifica dois registros únicos: {a}, {b}")
        manuais.add(tuple(sorted((lado_a[0], lado_b[0]))))
    vetados = {frozenset((a, b)) for a, b in vetados}
    membros = defaultdict(set)
    for row in df.itertuples():
        principal = row.canie_principal or row.canie_txt
        membros[principal].add(row.canie_txt)
    contas_manuais = defaultdict(set)
    for i, j in manuais:
        contas_manuais[i].add(j)
        contas_manuais[j].add(i)
    saida = []
    for i, j in sorted(candidatos.keys() | manuais):
        a, b = base.loc[i], base.loc[j]
        manual = (i, j) in manuais
        ax = leitura.get(i, (None, (), set(), False))
        bx = leitura.get(j, (None, (), set(), False))
        causa = []
        if a.canie_txt == b.canie_txt:
            causa.append("mesmo_numero_canie")
        envolvidos = membros[a.canie_principal or a.canie_txt] | membros[b.canie_principal or b.canie_txt]
        if any(v <= envolvidos for v in vetados):
            causa.append("decisao_anterior_cavidades_diferentes")
        if (vizinhos[i] | vizinhos[j] | contas_manuais[i] | contas_manuais[j]) - {i, j}:
            causa.append("terceiro_registro")
        if not manual:
            if ax[0] is None or ax[0] != bx[0]:
                causa.append("codigos_principais_diferentes")
            if not (ax[3] and bx[3]):
                causa.append("denominacao_adicional")
            if len(ax[2] | bx[2]) > 1:
                causa.append("tipos_diferentes")
            if any(p == q and (n, s) != (m, t)
                   for p, n, s in ax[1] for q, m, t in bx[1]):
                causa.append("serie_divergente")

        va, vb = (medidas_do_registro({k: serie.at[idx] for k, serie in medidas.items()})
                  for idx in (i, j))
        if any(va[k] != vb[k] for k in va.keys() & vb.keys()):
            causa.append("medidas_divergentes")
        if va.keys() - vb.keys() and vb.keys() - va.keys():
            causa.append("medidas_complementares")
        if causa:
            manter = remover = None
        else:
            ordem = [i] if len(va) > len(vb) else [j] if len(vb) > len(va) else [i, j]
            criterio = ["nivel_validacao_num", "tem_coordenada_valida", "data_cadastro_dt",
                        "tamanho_nome", "canie_txt"]
            primeiro = base.loc[ordem].sort_values(
                criterio, ascending=[False, False, False, False, True], na_position="last"
            ).index[0]
            manter, remover = (a, b) if primeiro == i else (b, a)

        comum = ax[1] & bx[1]
        saida.append({
            "canie_a": a.canie_txt, "canie_b": b.canie_txt,
            "nome_a": a.nome_original_preservado, "nome_b": b.nome_original_preservado,
            "longitude_num_a": a.longitude_num, "latitude_num_a": a.latitude_num,
            "longitude_num_b": b.longitude_num, "latitude_num_b": b.latitude_num,
            "distancia_metros": candidatos.get((i, j)),
            "codigos_comuns": "; ".join(f"{p}-{n}{s}" for p, n, s in sorted(comum)),
            "decisao": "revisar_manual" if causa else "confirmado_manual" if manual else "duplicidade_automatica",
            "motivo": "; ".join(causa), "id_principal": manter.id_linha if not causa else None,
            "id_remover": remover.id_linha if not causa else None,
        })
    return pd.DataFrame(saida, columns=[
        "canie_a", "canie_b", "nome_a", "nome_b",
        "longitude_num_a", "latitude_num_a", "longitude_num_b", "latitude_num_b",
        "distancia_metros", "codigos_comuns",
        "decisao", "motivo", "id_principal", "id_remover",
    ])


def aplicar_codigos(df, auditoria):
    """Consolida os pares isolados e redireciona os membros de grupos anteriores."""
    ativos = auditoria[auditoria["id_remover"].notna()]
    if ativos.empty:
        return df
    resultado = df.copy()
    por_linha = resultado.set_index("id_linha")
    for par in ativos.itertuples():
        manter = por_linha.loc[par.id_principal]
        antigos = resultado["id_linha_principal"].isin([par.id_principal, par.id_remover])
        atuais = resultado["id_linha"].isin([par.id_principal, par.id_remover])
        universo = antigos | atuais
        grupo = manter.grupo_duplicidade_auto or f"COD_TEC_{int(par.id_principal):06d}"
        resultado.loc[universo, "id_linha_principal"] = par.id_principal
        resultado.loc[universo, "canie_principal"] = manter.canie_txt
        resultado.loc[universo, "grupo_duplicidade_auto"] = grupo
        linha_manter = resultado["id_linha"].eq(par.id_principal)
        linha_remover = resultado["id_linha"].eq(par.id_remover)
        resultado.loc[linha_manter, "status_tratamento"] = "principal"
        resultado.loc[linha_remover, "status_tratamento"] = (
            "duplicado_remover_manual" if par.decisao == "confirmado_manual" else "duplicado_remover"
        )
        resultado.loc[linha_remover, "motivo_tratamento"] = par.decisao + " na etapa de códigos técnicos"
    return resultado

def consolidar_grupos_confirmados(df, confirmacoes, medidas, vetados=()):
    """Aplica grupos definidos por revisão humana e conserva todas as medidas originais na auditoria."""
    colunas = ["canie_membro", "canie_principal", "justificativa", "situacao"]
    colunas += [f"{m}_{lado}" for m in medidas for lado in ("original", "principal")]
    if confirmacoes.empty:
        return df, pd.DataFrame(columns=colunas)
    membros = df[~df.status_tratamento.isin(STATUS_REMOVIDO)].copy()
    ids = set(confirmacoes.canie_membro)
    membros = membros[membros.canie_txt.isin(ids)].set_index("canie_txt", drop=False)
    if not membros.index.is_unique or set(membros.index) != ids or confirmacoes.canie_membro.duplicated().any():
        raise ValueError("Cada membro confirmado deve identificar exatamente um registro remanescente.")
    grupos = confirmacoes.groupby("canie_principal", sort=False)
    resultado = df.copy()
    auditoria = []
    for principal, grupo in grupos:
        lista = set(grupo.canie_membro)
        if principal not in lista or len(lista) < 2:
            raise ValueError(f"O grupo de {principal} precisa incluir o principal e outro registro.")
        raiz = membros.loc[principal]
        antigos = resultado[resultado.canie_principal.isin(lista)]
        envolvidos = set(antigos.canie_txt) | lista
        if any({a, b} <= envolvidos for a, b in vetados):
            raise ValueError(f"O grupo de {principal} contraria uma decisão anterior.")
        notas = set(grupo.justificativa.str.strip()) - {""}
        valores = {i: medidas_do_registro({m: membros.at[i, c] for m,c in medidas.items()}) for i in lista}
        for i, v in valores.items():
            if v.keys() - valores[principal].keys():
                raise ValueError(f"O principal de {i} precisa preservar todas as medidas disponíveis.")
            if any(v[k] != valores[principal][k] for k in v) and not notas:
                raise ValueError(f"Medidas divergentes no grupo de {principal} exigem justificativa.")
        universo = resultado.canie_txt.isin(lista) | resultado.canie_principal.isin(lista)
        resultado.loc[universo, "canie_principal"] = principal
        resultado.loc[universo, "id_linha_principal"] = raiz.id_linha
        resultado.loc[universo, "grupo_duplicidade_auto"] = raiz.grupo_duplicidade_auto or f"CONF_{raiz.id_linha:06d}"
        for i in grupo.canie_membro:
            fonte = membros.loc[i]
            estado = "principal" if i == principal else "duplicado_remover_manual"
            selecionar = resultado.id_linha.eq(fonte.id_linha)
            resultado.loc[selecionar, "status_tratamento"] = estado
            resultado.loc[selecionar, "motivo_tratamento"] = "Grupo confirmado por revisão humana"
            linha = dict(canie_membro=i, canie_principal=principal,
                         justificativa=" | ".join(sorted(notas)), situacao=estado)
            for m,c in medidas.items():
                linha[f"{m}_original"] = fonte[c]
                linha[f"{m}_principal"] = raiz[c]
            auditoria.append(linha)
    return resultado, pd.DataFrame(auditoria, columns=colunas)
