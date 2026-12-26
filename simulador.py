from __future__ import annotations

import calendar
import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from banco import (
    EventoAcao,
    EventoCaixa,
    buscar_aportes,
    buscar_eventos_acao,
    buscar_eventos_caixa,
    buscar_precos,
)


def d(valor: str | float | int | Decimal) -> Decimal:
    return Decimal(str(valor))


def quant_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calcular_irrf_provento(
    tipo: str,
    valor_bruto: Decimal,
    data_pagamento: date,
    dividendos_pagos_no_mes: Decimal = Decimal("0.00"),
    aliquota_csv: Decimal | None = None,
) -> tuple[Decimal, Decimal]:
    tipo_norm = tipo.strip().upper()
    aliquota = Decimal("0")

    if tipo_norm == "JCP":
        aliquota = Decimal("0.175") if data_pagamento >= date(2026, 1, 1) else Decimal("0.15")
    elif tipo_norm == "DIV":
        if data_pagamento >= date(2026, 1, 1):
            total_mes = dividendos_pagos_no_mes + valor_bruto
            if total_mes > Decimal("50000.00"):
                aliquota = Decimal("0.10")
    elif aliquota_csv is not None:
        aliquota = aliquota_csv

    valor_liquido = quant_moeda(valor_bruto * (Decimal("1") - aliquota))
    return aliquota, valor_liquido


def quinto_dia_util(ano: int, mes: int, feriados: set[date] | None = None) -> date:
    feriados_set = feriados or set()
    dias_uteis = 0
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    ultimo_util: date | None = None

    for dia in range(1, ultimo_dia + 1):
        atual = date(ano, mes, dia)
        if atual.weekday() < 5 and atual not in feriados_set:
            dias_uteis += 1
            ultimo_util = atual
            if dias_uteis == 5:
                return atual

    if ultimo_util is not None:
        return ultimo_util
    return date(ano, mes, min(5, ultimo_dia))


def gerar_datas_quinto_dia_util(
    inicio: date,
    fim: date,
    feriados: set[date] | None = None,
) -> list[date]:
    datas: list[date] = []
    ano, mes = inicio.year, inicio.month
    while True:
        dt_5 = quinto_dia_util(ano, mes, feriados=feriados)
        if dt_5 > fim:
            break
        if dt_5 >= inicio:
            datas.append(dt_5)
        if mes == 12:
            ano += 1
            mes = 1
        else:
            mes += 1
    return datas


@dataclass
class ProventoPendente:
    data_com: date
    data_pagamento: date
    tipo: str
    valor_bruto_por_acao: Decimal
    qtd_base: Decimal
    aliquota_csv: Decimal

    @property
    def valor_bruto_total(self) -> Decimal:
        return quant_moeda(self.valor_bruto_por_acao * self.qtd_base)


def _preco_valido_na_data(
    precos: dict[date, Decimal],
    datas_ordenadas: list[date],
    alvo: date,
) -> Decimal | None:
    if alvo in precos:
        return precos[alvo]
    candidatos = [dt for dt in datas_ordenadas if dt <= alvo]
    if not candidatos:
        return None
    return precos[candidatos[-1]]


def _mapear_para_pregao_util(datas_precos: list[date], alvo: date) -> date | None:
    for dt in datas_precos:
        if dt >= alvo:
            return dt
    return None


def simular_db(
    db_path: Path,
    ticker: str,
    inicio: date,
    fim: date,
    reinvestir_proventos: bool = True,
    modo_compra: str = "inteiro",
    base_provento_no_dia: str = "abertura",
    aplicar_regras_fiscais: bool = True,
) -> dict[str, object]:
    return simular_fluxo_customizado(
        db_path=db_path,
        ticker=ticker,
        inicio=inicio,
        fim=fim,
        aporte_inicial=Decimal("0.00"),
        aportes_mensais_5_util={},
        aportes_ocasionais=[],
        retiradas=[],
        ano_proventos=fim.year,
        reinvestir_proventos=reinvestir_proventos,
        modo_compra=modo_compra,
        base_provento_no_dia=base_provento_no_dia,
        aplicar_regras_fiscais=aplicar_regras_fiscais,
        usar_aportes_db_quando_vazio=True,
    )


def simular_fluxo_customizado(
    db_path: Path,
    ticker: str,
    inicio: date,
    fim: date,
    aporte_inicial: Decimal = Decimal("0.00"),
    aportes_mensais_5_util: dict[tuple[int, int], Decimal] | None = None,
    aportes_ocasionais: list[tuple[date, Decimal]] | None = None,
    retiradas: list[tuple[date, Decimal]] | None = None,
    ano_proventos: int | None = None,
    reinvestir_proventos: bool = True,
    modo_compra: str = "inteiro",
    base_provento_no_dia: str = "abertura",
    aplicar_regras_fiscais: bool = True,
    usar_aportes_db_quando_vazio: bool = False,
    feriados: set[date] | None = None,
) -> dict[str, object]:
    if modo_compra != "inteiro":
        raise ValueError(f"Modo de compra não suportado: {modo_compra}")
    if base_provento_no_dia not in {"abertura", "fechamento"}:
        raise ValueError(f"Base de provento inválida: {base_provento_no_dia}")

    ticker_norm = ticker.strip().upper()
    precos = buscar_precos(db_path, ticker_norm)
    eventos_acao: list[EventoAcao] = buscar_eventos_acao(db_path, ticker_norm)
    eventos_caixa: list[EventoCaixa] = buscar_eventos_caixa(db_path, ticker_norm)
    aportes_db = buscar_aportes(db_path, ticker_norm)

    datas_precos = sorted(dt for dt in precos if inicio <= dt <= fim)
    if not datas_precos:
        raise ValueError(f"Sem preços para {ticker_norm} entre {inicio} e {fim}.")

    aportes_por_pregao: dict[date, Decimal] = {}

    if aporte_inicial > 0:
        dt_ini = _mapear_para_pregao_util(datas_precos, inicio)
        if dt_ini is not None:
            aportes_por_pregao[dt_ini] = quant_moeda(
                aportes_por_pregao.get(dt_ini, Decimal("0.00")) + aporte_inicial
            )

    if aportes_mensais_5_util:
        for (ano, mes), valor in aportes_mensais_5_util.items():
            if valor <= 0:
                continue
            dt_5 = quinto_dia_util(ano, mes, feriados=feriados)
            if inicio <= dt_5 <= fim:
                dt_exec = _mapear_para_pregao_util(datas_precos, dt_5)
                if dt_exec is not None:
                    aportes_por_pregao[dt_exec] = quant_moeda(
                        aportes_por_pregao.get(dt_exec, Decimal("0.00")) + valor
                    )

    if aportes_ocasionais:
        for dt_oc, valor in aportes_ocasionais:
            if valor <= 0 or not (inicio <= dt_oc <= fim):
                continue
            dt_exec = _mapear_para_pregao_util(datas_precos, dt_oc)
            if dt_exec is not None:
                aportes_por_pregao[dt_exec] = quant_moeda(
                    aportes_por_pregao.get(dt_exec, Decimal("0.00")) + valor
                )

    if not aportes_por_pregao and usar_aportes_db_quando_vazio:
        for dt_ap, valor in aportes_db.items():
            if inicio <= dt_ap <= fim and valor > 0:
                dt_exec = _mapear_para_pregao_util(datas_precos, dt_ap)
                if dt_exec is not None:
                    aportes_por_pregao[dt_exec] = quant_moeda(
                        aportes_por_pregao.get(dt_exec, Decimal("0.00")) + valor
                    )

    retiradas_por_pregao: dict[date, Decimal] = {}
    if retiradas:
        for dt_ret, valor in retiradas:
            if valor <= 0 or not (inicio <= dt_ret <= fim):
                continue
            dt_exec = _mapear_para_pregao_util(datas_precos, dt_ret)
            if dt_exec is not None:
                retiradas_por_pregao[dt_exec] = quant_moeda(
                    retiradas_por_pregao.get(dt_exec, Decimal("0.00")) + valor
                )

    acoes_por_data: dict[date, list[EventoAcao]] = {}
    for ev in eventos_acao:
        if inicio <= ev.data_ex <= fim:
            acoes_por_data.setdefault(ev.data_ex, []).append(ev)

    caixa_por_data_com: dict[date, list[EventoCaixa]] = {}
    for ev in eventos_caixa:
        if inicio <= ev.data_com <= fim:
            caixa_por_data_com.setdefault(ev.data_com, []).append(ev)

    qtd_acoes = Decimal("0")
    caixa_aportes = Decimal("0.00")
    caixa_proventos_reinvestiveis = Decimal("0.00")
    caixa_proventos_nao_reaplicado = Decimal("0.00")

    total_aportado = Decimal("0.00")
    total_retirado = Decimal("0.00")
    total_proventos_brutos = Decimal("0.00")
    total_proventos_pagos = Decimal("0.00")
    total_irrf_retido = Decimal("0.00")

    proventos_por_ano: dict[int, Decimal] = {}
    proventos_mensais_por_ano: dict[int, dict[int, Decimal]] = {}
    snapshots_mensais: dict[tuple[int, int], dict[str, object]] = {}

    pendentes: list[ProventoPendente] = []
    div_bruto_por_mes: dict[tuple[int, int], Decimal] = {}
    ledger: list[str] = []

    def executar_compra(dt: date, preco: Decimal, motivo: str) -> None:
        nonlocal qtd_acoes, caixa_aportes, caixa_proventos_reinvestiveis

        saldo_aportes = caixa_aportes
        saldo_prov = caixa_proventos_reinvestiveis if reinvestir_proventos else Decimal("0.00")
        saldo_total = saldo_aportes + saldo_prov

        if preco <= 0 or saldo_total < preco:
            return

        qtd_compra = int(saldo_total // preco)
        if qtd_compra <= 0:
            return

        custo_total = quant_moeda(Decimal(qtd_compra) * preco)
        usado_aportes = min(saldo_aportes, custo_total)
        usado_prov = quant_moeda(custo_total - usado_aportes)

        caixa_aportes = quant_moeda(caixa_aportes - usado_aportes)
        if reinvestir_proventos:
            caixa_proventos_reinvestiveis = quant_moeda(
                caixa_proventos_reinvestiveis - usado_prov
            )

        qtd_acoes += Decimal(qtd_compra)
        ledger.append(
            f"{dt.isoformat()} | COMPRA ({motivo}) | +{qtd_compra} @ R$ {preco:.2f} "
            f"(R$ {custo_total:.2f} | aportes R$ {usado_aportes:.2f} + prov R$ {usado_prov:.2f})"
        )

    def executar_retirada_vendendo_acoes(dt: date, preco: Decimal, alvo_dinheiro: Decimal) -> None:
        nonlocal qtd_acoes, caixa_aportes, total_retirado

        if preco <= 0 or qtd_acoes <= 0 or alvo_dinheiro <= 0:
            ledger.append(
                f"{dt.isoformat()} | RETIRADA IGNORADA | alvo=R$ {alvo_dinheiro:.2f} (sem ações)"
            )
            return

        qtd_disp = int(qtd_acoes)
        qtd_necessaria = int(math.ceil(alvo_dinheiro / preco))
        qtd_venda = min(qtd_disp, qtd_necessaria)
        if qtd_venda <= 0:
            return

        valor_venda = quant_moeda(Decimal(qtd_venda) * preco)
        qtd_acoes -= Decimal(qtd_venda)

        if valor_venda > alvo_dinheiro:
            troco = quant_moeda(valor_venda - alvo_dinheiro)
            caixa_aportes = quant_moeda(caixa_aportes + troco)
            total_retirado = quant_moeda(total_retirado + alvo_dinheiro)
            ledger.append(
                f"{dt.isoformat()} | RETIRADA (VENDA) | -{qtd_venda} @ R$ {preco:.2f} "
                f"= R$ {valor_venda:.2f} (saque R$ {alvo_dinheiro:.2f} + troco caixa R$ {troco:.2f})"
            )
        else:
            total_retirado = quant_moeda(total_retirado + valor_venda)
            ledger.append(
                f"{dt.isoformat()} | RETIRADA (VENDA) | -{qtd_venda} @ R$ {preco:.2f} "
                f"= R$ {valor_venda:.2f}"
            )

    for dt in datas_precos:
        preco_hoje = precos[dt]
        aporte_dia = Decimal("0.00")
        retirada_dia = Decimal("0.00")
        provento_dia = Decimal("0.00")
        eventos_dia: list[str] = []

        for ev_acao in acoes_por_data.get(dt, []):
            qtd_antes = qtd_acoes
            qtd_acoes = qtd_acoes * ev_acao.fator_qtd
            eventos_dia.append(f"{ev_acao.tipo} x{ev_acao.fator_qtd}")
            ledger.append(
                f"{dt.isoformat()} | {ev_acao.tipo} fator={ev_acao.fator_qtd} | "
                f"qtd {qtd_antes} -> {qtd_acoes}"
            )

        for ev_caixa in caixa_por_data_com.get(dt, []):
            if qtd_acoes <= 0:
                continue
            pendentes.append(
                ProventoPendente(
                    data_com=ev_caixa.data_com,
                    data_pagamento=ev_caixa.data_pagamento,
                    tipo=ev_caixa.tipo,
                    valor_bruto_por_acao=ev_caixa.valor_por_acao,
                    qtd_base=qtd_acoes,
                    aliquota_csv=ev_caixa.aliquota_retencao,
                )
            )
            bruto_prev = quant_moeda(ev_caixa.valor_por_acao * qtd_acoes)
            ledger.append(
                f"{dt.isoformat()} | PROVENTO APURADO ({ev_caixa.tipo}) | "
                f"pgto={ev_caixa.data_pagamento.isoformat()} | bruto=R$ {bruto_prev:.2f}"
            )

        pagos_hoje = [p for p in pendentes if p.data_pagamento <= dt]
        pendentes = [p for p in pendentes if p.data_pagamento > dt]

        for pend in pagos_hoje:
            bruto = pend.valor_bruto_total
            chave_mes = (pend.data_pagamento.year, pend.data_pagamento.month)

            if aplicar_regras_fiscais:
                div_mes_atual = div_bruto_por_mes.get(chave_mes, Decimal("0.00"))
                aliquota, liquido = calcular_irrf_provento(
                    tipo=pend.tipo,
                    valor_bruto=bruto,
                    data_pagamento=pend.data_pagamento,
                    dividendos_pagos_no_mes=div_mes_atual,
                    aliquota_csv=pend.aliquota_csv,
                )
                if pend.tipo.strip().upper() == "DIV":
                    div_bruto_por_mes[chave_mes] = div_mes_atual + bruto
            else:
                aliquota = pend.aliquota_csv
                liquido = quant_moeda(bruto * (Decimal("1") - aliquota))

            irrf = quant_moeda(bruto - liquido)
            total_proventos_brutos = quant_moeda(total_proventos_brutos + bruto)
            total_irrf_retido = quant_moeda(total_irrf_retido + irrf)
            total_proventos_pagos = quant_moeda(total_proventos_pagos + liquido)
            provento_dia = quant_moeda(provento_dia + liquido)

            ano_pg = pend.data_pagamento.year
            mes_pg = pend.data_pagamento.month
            proventos_por_ano[ano_pg] = quant_moeda(
                proventos_por_ano.get(ano_pg, Decimal("0.00")) + liquido
            )
            mapa_mes = proventos_mensais_por_ano.setdefault(
                ano_pg, {m: Decimal("0.00") for m in range(1, 13)}
            )
            mapa_mes[mes_pg] = quant_moeda(mapa_mes[mes_pg] + liquido)

            if reinvestir_proventos:
                caixa_proventos_reinvestiveis = quant_moeda(
                    caixa_proventos_reinvestiveis + liquido
                )
            else:
                caixa_proventos_nao_reaplicado = quant_moeda(
                    caixa_proventos_nao_reaplicado + liquido
                )

            pct_ir = (aliquota * Decimal("100")).quantize(Decimal("0.1"))
            eventos_dia.append(f"{pend.tipo} liq R$ {liquido:.2f}")
            ledger.append(
                f"{dt.isoformat()} | PROVENTO PAGO ({pend.tipo}) | "
                f"bruto=R$ {bruto:.2f} | IR={pct_ir}% (-R$ {irrf:.2f}) | liq=+R$ {liquido:.2f}"
            )

        if dt in aportes_por_pregao:
            aporte_dia = quant_moeda(aportes_por_pregao[dt])
            caixa_aportes = quant_moeda(caixa_aportes + aporte_dia)
            total_aportado = quant_moeda(total_aportado + aporte_dia)
            ledger.append(f"{dt.isoformat()} | APORTE | +R$ {aporte_dia:.2f}")

        executar_compra(dt, preco_hoje, motivo="fluxo")

        ret_antes = total_retirado
        if dt in retiradas_por_pregao:
            executar_retirada_vendendo_acoes(dt, preco_hoje, retiradas_por_pregao[dt])
            retirada_dia = quant_moeda(total_retirado - ret_antes)

        caixa_exib = (
            caixa_proventos_reinvestiveis
            if reinvestir_proventos
            else caixa_proventos_nao_reaplicado
        )
        valor_acoes_dia = quant_moeda(qtd_acoes * preco_hoje)
        patrimonio_dia = quant_moeda(valor_acoes_dia + caixa_exib + caixa_aportes)

        chave_snap = (dt.year, dt.month)
        prev_eventos = snapshots_mensais.get(chave_snap, {}).get("eventos", "")
        lista_ev = [e for e in str(prev_eventos).split("; ") if e] + eventos_dia
        snapshots_mensais[chave_snap] = {
            "competencia": f"{dt.year}-{dt.month:02d}",
            "ano": dt.year,
            "mes": dt.month,
            "data_ref": dt.isoformat(),
            "preco": float(preco_hoje),
            "qtd_acoes": float(qtd_acoes),
            "valor_acoes": float(valor_acoes_dia),
            "caixa": float(quant_moeda(caixa_exib + caixa_aportes)),
            "patrimonio": float(patrimonio_dia),
            "desembolso_acumulado": float(total_aportado),
            "proventos_acumulados": float(total_proventos_pagos),
            "retiradas_acumuladas": float(total_retirado),
            "eventos": "; ".join(dict.fromkeys(lista_ev)),
        }

    proventos_pendentes_pagamento = Decimal("0.00")
    for pend in pendentes:
        bruto = pend.valor_bruto_total
        chave_mes = (pend.data_pagamento.year, pend.data_pagamento.month)
        if aplicar_regras_fiscais:
            _, liquido_prev = calcular_irrf_provento(
                tipo=pend.tipo,
                valor_bruto=bruto,
                data_pagamento=pend.data_pagamento,
                dividendos_pagos_no_mes=div_bruto_por_mes.get(chave_mes, Decimal("0.00")),
                aliquota_csv=pend.aliquota_csv,
            )
        else:
            liquido_prev = quant_moeda(bruto * (Decimal("1") - pend.aliquota_csv))
        proventos_pendentes_pagamento = quant_moeda(
            proventos_pendentes_pagamento + liquido_prev
        )

    preco_final = _preco_valido_na_data(precos, datas_precos, fim)
    if preco_final is None:
        preco_final = precos[datas_precos[-1]]

    valor_acoes = quant_moeda(qtd_acoes * preco_final)
    caixa_proventos_exibido = (
        caixa_proventos_reinvestiveis
        if reinvestir_proventos
        else caixa_proventos_nao_reaplicado
    )
    patrimonio_final = quant_moeda(valor_acoes + caixa_proventos_exibido + caixa_aportes)
    patrimonio_com_pendentes = quant_moeda(
        patrimonio_final + proventos_pendentes_pagamento
    )

    ano_alvo = ano_proventos if ano_proventos is not None else fim.year
    proventos_ano_escolhido = proventos_por_ano.get(ano_alvo, Decimal("0.00"))
    distribuicao_mensal_ano = proventos_mensais_por_ano.get(
        ano_alvo, {m: Decimal("0.00") for m in range(1, 13)}
    )
    media_mensal_ano = quant_moeda(proventos_ano_escolhido / Decimal("12"))

    serie_mensal = [snapshots_mensais[k] for k in sorted(snapshots_mensais)]

    return {
        "ticker": ticker_norm,
        "inicio": inicio.isoformat(),
        "fim": fim.isoformat(),
        "reinvestir_proventos": reinvestir_proventos,
        "modo_compra": modo_compra,
        "total_aportado": total_aportado,
        "total_retirado": total_retirado,
        "desembolso_liquido": quant_moeda(total_aportado - total_retirado),
        "total_proventos_brutos": total_proventos_brutos,
        "total_proventos_pagos": total_proventos_pagos,
        "total_irrf_retido": total_irrf_retido,
        "proventos_pendentes_pagamento": proventos_pendentes_pagamento,
        "proventos_por_ano": proventos_por_ano,
        "ano_proventos": ano_alvo,
        "proventos_ano_escolhido": proventos_ano_escolhido,
        "media_mensal_ano": media_mensal_ano,
        "distribuicao_mensal_ano": distribuicao_mensal_ano,
        "serie_mensal": serie_mensal,
        "qtd_acoes": qtd_acoes,
        "preco_final": preco_final,
        "valor_acoes": valor_acoes,
        "caixa_proventos_nao_reaplicado": caixa_proventos_exibido,
        "caixa_aportes": caixa_aportes,
        "patrimonio_final": patrimonio_final,
        "patrimonio_com_pendentes": patrimonio_com_pendentes,
        "aportes_fora_janela": [],
        "ledger": ledger,
    }