from __future__ import annotations

import sqlite3
from bisect import bisect_right
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).parent
DB_PATH = RAIZ / "simulador.db"

CENT = Decimal("0.01")


def _d(valor: Any) -> Decimal:
    if isinstance(valor, Decimal):
        return valor
    if valor is None:
        return Decimal("0")
    return Decimal(str(valor).strip().replace(",", "."))


def _q2(valor: Decimal) -> Decimal:
    return valor.quantize(CENT, rounding=ROUND_HALF_UP)


def _formatar_rotulo_evento(tipo: str, descricao: str | None) -> str:
    desc = (descricao or "").strip()
    return desc if desc else f"{tipo} sem descrição"


def _colunas_tabela(conn: sqlite3.Connection, tabela: str) -> set[str]:
    return {
        str(row[1]).lower()
        for row in conn.execute(f"PRAGMA table_info({tabela})").fetchall()
    }


def _carregar_precos_brutos(
    conn: sqlite3.Connection,
    ticker: str,
    inicio: date,
    fim: date,
) -> list[tuple[date, Decimal]]:
    rows = conn.execute(
        """
        SELECT data, fechamento
        FROM precos_brutos
        WHERE ticker = ?
          AND mercado = '010'
          AND data >= ?
          AND data <= ?
        ORDER BY data ASC
        """,
        (ticker, inicio.isoformat(), fim.isoformat()),
    ).fetchall()
    return [(date.fromisoformat(dt), _d(fech)) for dt, fech in rows]


def _carregar_eventos_acao(
    conn: sqlite3.Connection,
    ticker: str,
) -> tuple[list[dict[str, Any]], int]:
    cols = _colunas_tabela(conn, "eventos_acao")
    col_data = next(
        (c for c in ("data_ex", "data_com", "data", "data_evento") if c in cols),
        None,
    )
    if not col_data:
        raise sqlite3.OperationalError(
            f"Tabela eventos_acao sem coluna de data reconhecida. Colunas: {sorted(cols)}"
        )

    col_desc = next(
        (c for c in ("descricao", "observacao", "obs", "historico") if c in cols),
        None,
    )
    expr_desc = col_desc if col_desc else "''"
    col_id = "id" if "id" in cols else "rowid"

    rows = conn.execute(
        f"""
        SELECT {col_id}, ticker, {col_data}, tipo, fator, {expr_desc}
        FROM eventos_acao
        WHERE ticker = ?
        ORDER BY {col_data} ASC, {col_id} ASC
        """,
        (ticker,),
    ).fetchall()

    eventos: list[dict[str, Any]] = []
    for r in rows:
        data_raw = str(r[2] or "").strip()[:10]
        if not data_raw:
            continue
        eventos.append(
            {
                "id": r[0],
                "ticker": r[1],
                "data_ex": date.fromisoformat(data_raw),
                "tipo": str(r[3] or "").strip().upper(),
                "fator": _d(r[4]),
                "descricao": str(r[5] or ""),
            }
        )
    return eventos, len(eventos)


def _carregar_eventos_caixa(
    conn: sqlite3.Connection,
    ticker: str,
) -> tuple[list[dict[str, Any]], int]:
    cols = _colunas_tabela(conn, "eventos_caixa")
    col_com = next(
        (c for c in ("data_com", "data_ex", "data") if c in cols),
        None,
    )
    if not col_com:
        raise sqlite3.OperationalError(
            f"Tabela eventos_caixa sem coluna de data_com reconhecida. Colunas: {sorted(cols)}"
        )

    col_valor = next(
        (c for c in ("valor_por_acao", "valor_bruto", "valor", "provento") if c in cols),
        None,
    )
    if not col_valor:
        raise sqlite3.OperationalError(
            f"Tabela eventos_caixa sem coluna de valor reconhecida. Colunas: {sorted(cols)}"
        )

    col_pgto = "data_pgto" if "data_pgto" in cols else col_com
    col_aliq = "aliquota_irrf" if "aliquota_irrf" in cols else "0"
    col_desc = next(
        (c for c in ("descricao", "observacao", "obs", "historico") if c in cols),
        None,
    )
    expr_desc = col_desc if col_desc else "''"
    col_id = "id" if "id" in cols else "rowid"

    rows = conn.execute(
        f"""
        SELECT {col_id}, ticker, {col_com}, {col_pgto}, tipo, {col_valor}, {col_aliq}, {expr_desc}
        FROM eventos_caixa
        WHERE ticker = ?
        ORDER BY COALESCE({col_pgto}, {col_com}) ASC, {col_id} ASC
        """,
        (ticker,),
    ).fetchall()

    eventos: list[dict[str, Any]] = []
    for r in rows:
        com_raw = str(r[2] or "").strip()[:10]
        pgto_raw = str(r[3] or "").strip()[:10]
        if not com_raw and not pgto_raw:
            continue
        dt_com = date.fromisoformat(com_raw or pgto_raw)
        dt_pgto = date.fromisoformat(pgto_raw or com_raw)
        eventos.append(
            {
                "id": r[0],
                "ticker": r[1],
                "data_com": dt_com,
                "data_pgto": dt_pgto,
                "tipo": str(r[4] or "").strip().upper(),
                "valor_por_acao": _d(r[5]),
                "aliquota_irrf": _d(r[6]),
                "descricao": str(r[7] or ""),
            }
        )
    return eventos, len(eventos)


def _registrar_snapshot_qtd(
    datas_snap: list[date],
    qtds_snap: list[Decimal],
    dt: date,
    qtd_acoes: Decimal,
) -> None:
    if datas_snap and datas_snap[-1] == dt:
        qtds_snap[-1] = qtd_acoes
    else:
        datas_snap.append(dt)
        qtds_snap.append(qtd_acoes)


def _qtd_na_data_com(
    datas_snap: list[date],
    qtds_snap: list[Decimal],
    dt_com: date,
    qtd_atual: Decimal,
) -> Decimal:
    if not datas_snap:
        return qtd_atual
    idx = bisect_right(datas_snap, dt_com) - 1
    if idx < 0:
        return Decimal("0")
    return qtds_snap[idx]


def _comprar_inteiro(
    qtd_acoes: Decimal,
    caixa: Decimal,
    preco: Decimal,
    motivo: str,
    dt: date,
    ledger: list[str],
) -> tuple[Decimal, Decimal, Decimal]:
    if preco <= 0 or caixa < preco:
        return qtd_acoes, caixa, Decimal("0.00")
    qtd_compra = (caixa / preco).to_integral_value(rounding=ROUND_DOWN)
    if qtd_compra <= 0:
        return qtd_acoes, caixa, Decimal("0.00")
    custo = _q2(qtd_compra * preco)
    qtd_acoes += qtd_compra
    caixa = _q2(caixa - custo)
    ledger.append(
        f"{dt.isoformat()} | COMPRA ({motivo}) | +{qtd_compra} @ R$ {_q2(preco)} | custo R$ {custo}"
    )
    return qtd_acoes, caixa, custo


def _vender_para_resgate(
    qtd_acoes: Decimal,
    caixa: Decimal,
    preco: Decimal,
    alvo_liquido: Decimal,
    dt: date,
    ledger: list[str],
) -> tuple[Decimal, Decimal, Decimal]:
    if preco <= 0 or alvo_liquido <= 0 or qtd_acoes <= 0:
        return qtd_acoes, caixa, Decimal("0.00")
    qtd_necessaria = (alvo_liquido / preco).to_integral_value(rounding=ROUND_HALF_UP)
    qtd_venda = min(qtd_acoes, max(Decimal("1"), qtd_necessaria))
    receita = _q2(qtd_venda * preco)
    qtd_acoes -= qtd_venda
    caixa = _q2(caixa + receita)
    ledger.append(
        f"{dt.isoformat()} | VENDA (RESGATE) | -{qtd_venda} @ R$ {_q2(preco)} | receita R$ {receita}"
    )
    return qtd_acoes, caixa, receita


def simular_realidade_bruta(
    db_path: Path,
    ticker: str,
    inicio: date,
    fim: date,
    aporte_inicial: Decimal,
    aportes_programados: dict[date, Decimal] | None = None,
    reinvestir_proventos: bool = True,
    aplicar_regras_fiscais: bool = True,
    retiradas_programadas: dict[date, Decimal] | None = None,
    ano_proventos: int | None = None,
) -> dict[str, Any]:
    ticker_norm = ticker.strip().upper().replace(".SA", "")
    aportes_map = {
        k: _q2(_d(v))
        for k, v in (aportes_programados or {}).items()
        if _d(v) > 0
    }
    retiradas_map = {
        k: _q2(_d(v))
        for k, v in (retiradas_programadas or {}).items()
        if _d(v) > 0
    }

    with sqlite3.connect(db_path) as conn:
        precos = _carregar_precos_brutos(conn, ticker_norm, inicio, fim)
        if not precos:
            raise ValueError(
                f"Sem preços brutos (COTAHIST) para {ticker_norm} entre {inicio} e {fim}."
            )
        eventos_acao, total_ev_acao = _carregar_eventos_acao(conn, ticker_norm)
        eventos_caixa, total_ev_caixa = _carregar_eventos_caixa(conn, ticker_norm)

    preco_por_data = dict(precos)
    datas_pregao = [dt for dt, _ in precos]

    acoes_por_data: dict[date, list[dict[str, Any]]] = {}
    for ev in eventos_acao:
        dt_ex = ev["data_ex"]
        if inicio <= dt_ex <= fim:
            acoes_por_data.setdefault(dt_ex, []).append(ev)

    caixa_por_data: dict[date, list[dict[str, Any]]] = {}
    for ev in eventos_caixa:
        dt_pgto = ev["data_pgto"] or ev["data_com"]
        if inicio <= dt_pgto <= fim:
            caixa_por_data.setdefault(dt_pgto, []).append(ev)

    qtd_acoes = Decimal("0")
    caixa = _q2(_d(aporte_inicial))
    desembolso_total = _q2(_d(aporte_inicial))
    retirado_total = Decimal("0.00")
    proventos_brutos_total = Decimal("0.00")
    irrf_total = Decimal("0.00")
    proventos_liquidos_total = Decimal("0.00")
    sobras_fracao_estimadas = Decimal("0.00")

    datas_snap: list[date] = []
    qtds_snap: list[Decimal] = []

    ano_ref = ano_proventos if ano_proventos is not None else fim.year
    proventos_ano_escolhido = Decimal("0.00")
    distribuicao_mensal_ano: dict[int, Decimal] = {m: Decimal("0.00") for m in range(1, 13)}

    ledger: list[str] = []
    serie_mensal: list[dict[str, Any]] = []
    competencia_atual: tuple[int, int] | None = None
    ultimo_preco = precos[0][1]

    aportes_pendentes = dict(aportes_map)
    retiradas_pendentes = dict(retiradas_map)

    for idx, dt in enumerate(datas_pregao):
        preco = preco_por_data[dt]
        ultimo_preco = preco

        # 1. Eventos societários (data_ex) antes de compras do dia
        for ev in acoes_por_data.get(dt, []):
            fator = ev["fator"]
            if fator > 0 and qtd_acoes > 0:
                antes = qtd_acoes
                exato = qtd_acoes * fator
                if ev["tipo"] == "BONIFICACAO":
                    nova_qtd = exato.to_integral_value(rounding=ROUND_DOWN)
                    sobra_frac = exato - nova_qtd
                    if sobra_frac > 0:
                        sobras_fracao_estimadas += sobra_frac
                else:
                    nova_qtd = exato.to_integral_value(rounding=ROUND_HALF_UP)
                qtd_acoes = nova_qtd
                _registrar_snapshot_qtd(datas_snap, qtds_snap, dt, qtd_acoes)
                rotulo = _formatar_rotulo_evento(ev["tipo"], ev["descricao"])
                ledger.append(
                    f"{dt.isoformat()} | {ev['tipo']} (x{fator}) | {antes} -> {qtd_acoes} | {rotulo}"
                )

        # 2. Aporte inicial no primeiro pregão
        if idx == 0 and desembolso_total > 0:
            qtd_acoes, caixa, _ = _comprar_inteiro(
                qtd_acoes, caixa, preco, "APORTE_INICIAL", dt, ledger
            )
            _registrar_snapshot_qtd(datas_snap, qtds_snap, dt, qtd_acoes)

        # 3. Aportes programados (dinheiro novo -> entra em caixa e em desembolso_total)
        datas_aporte_aplicar = [d_ap for d_ap in sorted(aportes_pendentes) if d_ap <= dt]
        for d_ap in datas_aporte_aplicar:
            valor_ap = aportes_pendentes.pop(d_ap)
            caixa = _q2(caixa + valor_ap)
            desembolso_total = _q2(desembolso_total + valor_ap)
            qtd_acoes, caixa, _ = _comprar_inteiro(
                qtd_acoes,
                caixa,
                preco,
                f"APORTE_{d_ap.isoformat()}",
                dt,
                ledger,
            )
            _registrar_snapshot_qtd(datas_snap, qtds_snap, dt, qtd_acoes)

        # 4. Resgates / retiradas (sem dupla subtração de caixa)
        datas_ret_aplicar = [d_rt for d_rt in sorted(retiradas_pendentes) if d_rt <= dt]
        for d_rt in datas_ret_aplicar:
            valor_rt = retiradas_pendentes.pop(d_rt)
            qtd_acoes, caixa, receita = _vender_para_resgate(
                qtd_acoes, caixa, preco, valor_rt, dt, ledger
            )
            retirado_total = _q2(retirado_total + receita)
            _registrar_snapshot_qtd(datas_snap, qtds_snap, dt, qtd_acoes)

        # 5. Proventos pagos na data_pgto, calculados pela posição congelada em data_com
        for ev in caixa_por_data.get(dt, []):
            qtd_elegivel = _qtd_na_data_com(datas_snap, qtds_snap, ev["data_com"], qtd_acoes)
            if qtd_elegivel <= 0 or ev["valor_por_acao"] <= 0:
                continue
            bruto = _q2(qtd_elegivel * ev["valor_por_acao"])
            if aplicar_regras_fiscais:
                aliq = ev["aliquota_irrf"]
                if aliq <= 0 and ev["tipo"] == "JCP":
                    aliq = Decimal("0.15")
            else:
                aliq = Decimal("0")
            irrf = _q2(bruto * aliq)
            liq = _q2(bruto - irrf)

            proventos_brutos_total = _q2(proventos_brutos_total + bruto)
            irrf_total = _q2(irrf_total + irrf)
            proventos_liquidos_total = _q2(proventos_liquidos_total + liq)
            caixa = _q2(caixa + liq)

            if dt.year == ano_ref:
                proventos_ano_escolhido = _q2(proventos_ano_escolhido + liq)
                distribuicao_mensal_ano[dt.month] = _q2(
                    distribuicao_mensal_ano[dt.month] + liq
                )

            rotulo = _formatar_rotulo_evento(ev["tipo"], ev["descricao"])
            ledger.append(
                f"{dt.isoformat()} | PROVENTO {ev['tipo']} ({rotulo}) "
                f"| com {ev['data_com'].isoformat()} / base {qtd_elegivel} "
                f"| bruto R$ {bruto} | IRRF R$ {irrf} | liq R$ {liq}"
            )

            if reinvestir_proventos and caixa >= preco:
                qtd_acoes, caixa, _ = _comprar_inteiro(
                    qtd_acoes, caixa, preco, "REINVESTIMENTO", dt, ledger
                )
                _registrar_snapshot_qtd(datas_snap, qtds_snap, dt, qtd_acoes)

        _registrar_snapshot_qtd(datas_snap, qtds_snap, dt, qtd_acoes)

        comp = (dt.year, dt.month)
        valor_acoes_atual = _q2(qtd_acoes * preco)
        ponto_serie = {
            "competencia": f"{dt.year}-{dt.month:02d}",
            "preco_bruto": float(preco),
            "qtd_acoes": float(qtd_acoes),
            "valor_acoes": float(valor_acoes_atual),
            "caixa_livre": float(caixa),
            "patrimonio": float(_q2(valor_acoes_atual + caixa)),
            "desembolso_acumulado": float(desembolso_total),
            "proventos_liquidos_acum": float(proventos_liquidos_total),
        }
        if comp != competencia_atual:
            competencia_atual = comp
            serie_mensal.append(ponto_serie)
        else:
            serie_mensal[-1].update(ponto_serie)

    valor_acoes_final = _q2(qtd_acoes * ultimo_preco)
    patrimonio_final = _q2(valor_acoes_final + caixa)
    media_mensal_ano = _q2(proventos_ano_escolhido / Decimal("12"))

    return {
        "ticker": ticker_norm,
        "data_inicio": inicio.isoformat(),
        "data_fim": fim.isoformat(),
        "preco_final_bruto": ultimo_preco,
        "qtd_acoes": qtd_acoes,
        "caixa_livre": caixa,
        "valor_acoes": valor_acoes_final,
        "patrimonio_total": patrimonio_final,
        "patrimonio_final": patrimonio_final,
        "desembolso_total": desembolso_total,
        "total_aportado": desembolso_total,
        "total_retirado": retirado_total,
        "proventos_brutos_total": proventos_brutos_total,
        "irrf_total": irrf_total,
        "total_irrf_retido": irrf_total,
        "proventos_liquidos_total": proventos_liquidos_total,
        "total_proventos_pagos": proventos_liquidos_total,
        "ano_proventos": ano_ref,
        "proventos_ano_escolhido": proventos_ano_escolhido,
        "media_mensal_ano": media_mensal_ano,
        "distribuicao_mensal_ano": distribuicao_mensal_ano,
        "serie_mensal": serie_mensal,
        "sobras_fracao_estimadas": sobras_fracao_estimadas,
        "total_eventos_caixa_base": total_ev_caixa,
        "total_eventos_acao_base": total_ev_acao,
        "ledger": ledger,
    }


def simular_fluxo_realidade_bruta(
    db_path: Path,
    ticker: str,
    inicio: date,
    fim: date,
    aporte_inicial: Decimal,
    aportes_mensais_5_util: dict[tuple[int, int], Decimal],
    aportes_ocasionais: list[tuple[date, Decimal]],
    retiradas: list[tuple[date, Decimal]],
    ano_proventos: int,
    reinvestir_proventos: bool = True,
    aplicar_regras_fiscais: bool = True,
    datas_5_util: list[date] | None = None,
) -> dict[str, Any]:
    aportes_programados: dict[date, Decimal] = {}
    if datas_5_util:
        for dt_5 in datas_5_util:
            chave = (dt_5.year, dt_5.month)
            val = aportes_mensais_5_util.get(chave, Decimal("0"))
            if val > 0:
                aportes_programados[dt_5] = _q2(
                    aportes_programados.get(dt_5, Decimal("0")) + val
                )

    for dt_ev, val_ev in aportes_ocasionais:
        if val_ev > 0:
            aportes_programados[dt_ev] = _q2(
                aportes_programados.get(dt_ev, Decimal("0")) + val_ev
            )

    retiradas_programadas: dict[date, Decimal] = {}
    for dt_rt, val_rt in retiradas:
        if val_rt > 0:
            retiradas_programadas[dt_rt] = _q2(
                retiradas_programadas.get(dt_rt, Decimal("0")) + val_rt
            )

    return simular_realidade_bruta(
        db_path=db_path,
        ticker=ticker,
        inicio=inicio,
        fim=fim,
        aporte_inicial=aporte_inicial,
        aportes_programados=aportes_programados,
        reinvestir_proventos=reinvestir_proventos,
        aplicar_regras_fiscais=aplicar_regras_fiscais,
        retiradas_programadas=retiradas_programadas,
        ano_proventos=ano_proventos,
    )