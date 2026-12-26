from __future__ import annotations

import os
import sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd
import streamlit as st

from banco import buscar_precos, listar_tickers
from coletar_bbas3 import CATALOGO_PADRAO_B3, coletar_ativo, coletar_lote
from motor_bruto import simular_fluxo_realidade_bruta
from simulador import d, gerar_datas_quinto_dia_util

RAIZ = Path(__file__).parent
DB_PATH = RAIZ / "simulador.db"

NOMES_MESES = {
    1: "Jan",
    2: "Fev",
    3: "Mar",
    4: "Abr",
    5: "Mai",
    6: "Jun",
    7: "Jul",
    8: "Ago",
    9: "Set",
    10: "Out",
    11: "Nov",
    12: "Dez",
}

TIPOS_EVENTO_EXTRA = [
    "13º Salário",
    "Férias",
    "Gratificação",
    "Restituição IR",
    "Outro",
]

SALARIOS_MINIMOS_OFICIAIS: dict[int, float] = {
    2000: 151.00,
    2001: 180.00,
    2002: 200.00,
    2003: 240.00,
    2004: 260.00,
    2005: 300.00,
    2006: 350.00,
    2007: 380.00,
    2008: 415.00,
    2009: 465.00,
    2010: 510.00,
    2011: 545.00,
    2012: 622.00,
    2013: 678.00,
    2014: 724.00,
    2015: 788.00,
    2016: 880.00,
    2017: 937.00,
    2018: 954.00,
    2019: 998.00,
    2020: 1045.00,
    2021: 1100.00,
    2022: 1212.00,
    2023: 1320.00,
    2024: 1412.00,
    2025: 1518.00,
    2026: 1621.00,
    2027: 1621.00,
}


def _normalizar_ticker(raw: str) -> str:
    limpo = (raw or "").strip().upper()
    if limpo.endswith(".SA"):
        limpo = limpo[:-3]
    return limpo


def _ambiente_hospedado_cloud() -> bool:
    return bool(
        os.environ.get("STREAMLIT_SHARING_MODE")
        or (
            os.environ.get("STREAMLIT_SERVER_HEADLESS") == "true"
            and Path("/mount/src").exists()
        )
    )


def _listar_tickers_brutos(db_path: Path) -> list[str]:
    if not db_path.exists():
        return []
    with sqlite3.connect(db_path) as conn:
        tabelas = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "precos_brutos" not in tabelas:
            return []
        rows = conn.execute(
            "SELECT DISTINCT ticker FROM precos_brutos WHERE ticker IS NOT NULL ORDER BY ticker"
        ).fetchall()
        return [str(r[0]).strip().upper() for r in rows if r[0]]


def _auditar_banco_bruto(db_path: Path, ticker: str) -> dict[str, object]:
    info: dict[str, object] = {
        "total_precos_brutos": 0,
        "precos_ticker": 0,
        "min_data": None,
        "max_data": None,
        "qtd_jcp": 0,
        "qtd_div": 0,
    }
    if not db_path.exists():
        return info
    with sqlite3.connect(db_path) as conn:
        tabelas = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "precos_brutos" in tabelas:
            info["total_precos_brutos"] = conn.execute(
                "SELECT COUNT(*) FROM precos_brutos"
            ).fetchone()[0]
            row = conn.execute(
                "SELECT COUNT(*), MIN(data), MAX(data) FROM precos_brutos WHERE ticker=?",
                (ticker,),
            ).fetchone()
            info["precos_ticker"] = row[0] or 0
            info["min_data"] = row[1]
            info["max_data"] = row[2]
        if "eventos_caixa" in tabelas:
            for tipo, qtd in conn.execute(
                "SELECT tipo, COUNT(*) FROM eventos_caixa WHERE ticker=? GROUP BY tipo",
                (ticker,),
            ).fetchall():
                if (tipo or "").upper() == "JCP":
                    info["qtd_jcp"] = qtd
                elif (tipo or "").upper() == "DIV":
                    info["qtd_div"] = qtd
    return info


def _anos_precos_brutos(db_path: Path, ticker: str, inicio: date, fim: date) -> list[int]:
    if not db_path.exists():
        return []
    with sqlite3.connect(db_path) as conn:
        tabelas = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "precos_brutos" not in tabelas:
            return []
        rows = conn.execute(
            """
            SELECT DISTINCT substr(data, 1, 4)
            FROM precos_brutos
            WHERE ticker = ? AND data >= ? AND data <= ?
            ORDER BY 1
            """,
            (ticker, inicio.isoformat(), fim.isoformat()),
        ).fetchall()
        return [int(r[0]) for r in rows if r[0] and str(r[0]).isdigit()]


def _salario_oficial_ano(ano: int) -> float:
    if ano in SALARIOS_MINIMOS_OFICIAIS:
        return SALARIOS_MINIMOS_OFICIAIS[ano]
    anos_ordenados = sorted(SALARIOS_MINIMOS_OFICIAIS)
    if ano < anos_ordenados[0]:
        return SALARIOS_MINIMOS_OFICIAIS[anos_ordenados[0]]
    return SALARIOS_MINIMOS_OFICIAIS[anos_ordenados[-1]]


def _metade_salario_ano(ano: int, salarios_editados: dict[int, float]) -> float:
    salario = float(salarios_editados.get(ano, _salario_oficial_ano(ano)))
    return round(salario * 0.5, 2)


def _formatar_brl(valor: object) -> str:
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
        if not dec.is_finite():
            dec = Decimal("0.00")
    except (InvalidOperation, ValueError, TypeError):
        dec = Decimal("0.00")
    quantizado = dec.quantize(Decimal("0.01"))
    sinal = "-" if quantizado < 0 else ""
    absoluto = f"{abs(quantizado):,.2f}"
    formatado = absoluto.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sinal}R$ {formatado}"


def _formatar_qtd_acoes(valor: object) -> str:
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError, TypeError):
        return str(valor)
    if dec == dec.to_integral_value():
        return f"{int(dec):,}".replace(",", ".")
    normalizado = format(dec.normalize(), "f")
    if "." in normalizado:
        parte_int, parte_dec = normalizado.split(".", 1)
        parte_dec = parte_dec.rstrip("0")
        parte_int_fmt = f"{int(parte_int):,}".replace(",", ".")
        return f"{parte_int_fmt},{parte_dec}" if parte_dec else parte_int_fmt
    return normalizado


def _gerar_grade_mensal_5_util(
    inicio: date,
    fim: date,
    regras_anuais: dict[int, tuple[Decimal, Decimal]],
    valor_padrao: Decimal = Decimal("1000.00"),
) -> pd.DataFrame:
    datas_5 = gerar_datas_quinto_dia_util(inicio, fim)
    linhas = []
    for dt_5 in datas_5:
        if dt_5.year in regras_anuais:
            salario, pct = regras_anuais[dt_5.year]
            valor = (salario * (pct / Decimal("100"))).quantize(Decimal("0.01"))
        else:
            valor = valor_padrao
        linhas.append(
            {
                "ano": dt_5.year,
                "mes": dt_5.month,
                "competencia": f"{dt_5.year}-{dt_5.month:02d}",
                "data_5_util": dt_5.isoformat(),
                "valor": float(valor),
            }
        )
    return pd.DataFrame(linhas)


def _construir_decimos_terceiros(
    inicio: date,
    fim: date,
    salarios_editados: dict[int, float],
    inicio_seq: int = 0,
) -> tuple[list[dict], int]:
    eventos: list[dict] = []
    seq = inicio_seq
    for ano in range(inicio.year, fim.year + 1):
        dt_13 = date(ano, 12, 20)
        if dt_13 < inicio or dt_13 > fim:
            continue
        seq += 1
        eventos.append(
            {
                "id": seq,
                "tipo": "13º Salário",
                "data": dt_13,
                "valor": _metade_salario_ano(ano, salarios_editados),
                "auto_13": True,
                "ano_ref": ano,
            }
        )
    return eventos, seq


def _inicializar_estado(inicio: date, fim: date) -> None:
    if "salarios_editados" not in st.session_state:
        st.session_state["salarios_editados"] = {}
    if "pcts_editados" not in st.session_state:
        st.session_state["pcts_editados"] = {}
    if "seq_evento_extra" not in st.session_state:
        st.session_state["seq_evento_extra"] = 0
    if "eventos_aportes_extras" not in st.session_state:
        eventos_13, seq = _construir_decimos_terceiros(
            inicio, fim, st.session_state["salarios_editados"], 0
        )
        st.session_state["eventos_aportes_extras"] = eventos_13
        st.session_state["seq_evento_extra"] = seq
    if "tickers_extras" not in st.session_state:
        st.session_state["tickers_extras"] = []
    if "ativo_selecionado" not in st.session_state:
        st.session_state["ativo_selecionado"] = "BBAS3"


def _adicionar_evento_extra(tipo: str, dt: date, valor: float = 0.0) -> None:
    st.session_state["seq_evento_extra"] += 1
    novo_id = st.session_state["seq_evento_extra"]
    st.session_state["eventos_aportes_extras"].append(
        {
            "id": novo_id,
            "tipo": tipo,
            "data": dt,
            "valor": float(valor),
            "auto_13": False,
            "ano_ref": dt.year,
        }
    )


def _regenerar_13_salario(inicio: date, fim: date, preservar_outros: bool = True) -> None:
    atuais = st.session_state.get("eventos_aportes_extras", [])
    outros = (
        [ev for ev in atuais if not ev.get("auto_13", False)]
        if preservar_outros
        else []
    )
    seq_base = max(
        [st.session_state.get("seq_evento_extra", 0)]
        + [ev["id"] for ev in atuais]
        + [0]
    )
    novos_13, novo_seq = _construir_decimos_terceiros(
        inicio, fim, st.session_state.get("salarios_editados", {}), seq_base
    )
    for ev in atuais:
        ev_id = ev["id"]
        for prefix in ("ev_tipo_", "ev_dt_", "ev_val_"):
            st.session_state.pop(f"{prefix}{ev_id}", None)
    st.session_state["eventos_aportes_extras"] = novos_13 + outros
    st.session_state["seq_evento_extra"] = novo_seq


def _renderizar_destaque_ativo(
    ativo: str,
    total_pregoes_ativo: int,
    total_base_bruta: int,
    min_data: str | None,
    max_data: str | None,
) -> None:
    janela_txt = f"{min_data} a {max_data}" if min_data and max_data else "sem histórico"
    st.markdown(
        f"""
        <div style="
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 12px;
            background: linear-gradient(90deg, #0f172a 0%, #1e293b 100%);
            color: #f8fafc;
            padding: 12px 18px;
            border-radius: 10px;
            border-left: 6px solid #10b981;
            margin: 6px 0 14px 0;
        ">
            <div>
                <div style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: #94a3b8;">
                    Ativo em simulação (realidade bruta COTAHIST)
                </div>
                <div style="font-size: 24px; font-weight: 800; color: #34d399; line-height: 1.15;">
                    {ativo}
                </div>
            </div>
            <div style="font-size: 13px; color: #cbd5e1; text-align: right;">
                Ativo: <strong>{total_pregoes_ativo:,}</strong> pregões ({janela_txt})<br/>
                Base bruta total: <strong>{total_base_bruta:,}</strong> registros
            </div>
        </div>
        """.replace(",", "."),
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(page_title="Simulador B3 — Fidelidade Real", layout="wide")
    st.title("Simulador de Investimentos B3 (Fidelidade Real)")

    tickers_brutos = _listar_tickers_brutos(DB_PATH)
    tickers_banco = listar_tickers(DB_PATH)
    _inicializar_estado(date(2000, 1, 3), date(2026, 12, 23))

    opcoes_ativos = list(
        dict.fromkeys(
            tickers_brutos
            + tickers_banco
            + CATALOGO_PADRAO_B3
            + st.session_state["tickers_extras"]
            + [st.session_state["ativo_selecionado"]]
        )
    )

    ativo_atual = _normalizar_ticker(st.session_state["ativo_selecionado"])
    if ativo_atual not in opcoes_ativos:
        ativo_atual = "BBAS3" if "BBAS3" in opcoes_ativos else opcoes_ativos[0]
    st.session_state["ativo_selecionado"] = ativo_atual

    modo_cloud = _ambiente_hospedado_cloud()

    with st.sidebar:
        st.header("Parâmetros principais")
        ativo = st.selectbox(
            "ATIVO",
            options=opcoes_ativos,
            index=opcoes_ativos.index(ativo_atual),
        )
        ativo = _normalizar_ticker(ativo)
        st.session_state["ativo_selecionado"] = ativo

        novo_ticker = _normalizar_ticker(
            st.text_input(
                "Adicionar ticker B3 (ex: PRIO3, SANB11)",
                value="",
                placeholder="Digite o código...",
                key="input_novo_ticker",
            )
        )
        if novo_ticker and st.button("➕ Incluir ticker", use_container_width=True):
            if novo_ticker not in opcoes_ativos and novo_ticker not in st.session_state["tickers_extras"]:
                st.session_state["tickers_extras"].append(novo_ticker)
            st.session_state["ativo_selecionado"] = novo_ticker
            st.rerun()

        data_inicial = st.date_input(
            "DATA INICIAL",
            value=date(2000, 1, 3),
            min_value=date(1990, 1, 1),
            max_value=date(2100, 12, 31),
            key="data_inicial_sim",
        )
        data_final = st.date_input(
            "DATA FINAL",
            value=date(2026, 12, 23),
            min_value=date(1990, 1, 1),
            max_value=date(2100, 12, 31),
            key="data_final_sim",
        )
        aporte_inicial = st.number_input(
            "APORTE INICIAL (R$)", min_value=0.0, value=1000.0, step=50.0
        )

        if modo_cloud:
            st.caption(
                "Modo online (somente leitura): a simulação usa diretamente os "
                "preços brutos COTAHIST já presentes em simulador.db."
            )
        else:
            if st.button("🔄 Coletar / Atualizar Ativo", use_container_width=True):
                with st.spinner(f"Coletando {ativo} de {data_inicial} até {data_final}..."):
                    try:
                        resumo_coleta = coletar_ativo(
                            ticker_b3=ativo,
                            inicio=data_inicial.isoformat(),
                            fim=data_final.isoformat(),
                            pasta_destino=RAIZ / "data" / ativo,
                            sobrescrever_eventos_caixa=True,
                            importar_no_banco=True,
                            db_path=DB_PATH,
                        )
                        st.success(
                            f"Atualizado! {resumo_coleta['precos']} pregões importados."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(
                            f"Falha ao atualizar {ativo} ({exc}). "
                            "A simulação continua com os dados já gravados em simulador.db."
                        )

            if st.button("📦 Coletar Catálogo B3", use_container_width=True):
                with st.spinner("Baixando catálogo padrão B3..."):
                    try:
                        coletar_lote(
                            tickers=CATALOGO_PADRAO_B3,
                            inicio=data_inicial.isoformat(),
                            fim=data_final.isoformat(),
                            sobrescrever_eventos_caixa=False,
                            db_path=DB_PATH,
                        )
                        st.success("Catálogo B3 atualizado no banco.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Erro no lote: {exc}")

        st.divider()
        st.subheader("Aportes Ocasionais (13º, Férias, Gratificação)")
        c_add, c_limpa = st.columns([3, 2])
        with c_add:
            if st.button("➕ Adicionar evento", use_container_width=True):
                _adicionar_evento_extra("Gratificação", data_final, 0.0)
                st.rerun()
        with c_limpa:
            if st.button("Limpar", use_container_width=True):
                st.session_state["eventos_aportes_extras"] = []
                st.session_state["seq_evento_extra"] = 0
                st.rerun()

        if st.button("🎄 Gerar 13º (20/12 = 50% salário)", use_container_width=True):
            _regenerar_13_salario(data_inicial, data_final, preservar_outros=True)
            st.rerun()

        lista_ocasionais: list[tuple[date, Decimal]] = []
        ids_remover: list[int] = []

        for idx, ev in enumerate(st.session_state["eventos_aportes_extras"]):
            ev_id = ev["id"]
            with st.container(border=True):
                c_top_lbl, c_top_rm = st.columns([8, 2])
                with c_top_lbl:
                    tipo_atual = ev.get("tipo", "Outro")
                    idx_tipo = (
                        TIPOS_EVENTO_EXTRA.index(tipo_atual)
                        if tipo_atual in TIPOS_EVENTO_EXTRA
                        else len(TIPOS_EVENTO_EXTRA) - 1
                    )
                    novo_tipo = st.selectbox(
                        f"Evento #{idx + 1}",
                        options=TIPOS_EVENTO_EXTRA,
                        index=idx_tipo,
                        key=f"ev_tipo_{ev_id}",
                        label_visibility="collapsed",
                    )
                with c_top_rm:
                    if st.button("✖", key=f"ev_rm_{ev_id}", help="Remover evento"):
                        ids_remover.append(ev_id)

                c_dt, c_val = st.columns([5, 5])
                with c_dt:
                    nova_dt = st.date_input(
                        "Data certa",
                        value=ev["data"],
                        min_value=date(1990, 1, 1),
                        max_value=date(2100, 12, 31),
                        key=f"ev_dt_{ev_id}",
                    )
                with c_val:
                    novo_val = st.number_input(
                        "Valor (R$)",
                        min_value=0.0,
                        value=float(ev["valor"]),
                        step=50.0,
                        key=f"ev_val_{ev_id}",
                    )

                ev["tipo"] = novo_tipo
                ev["data"] = nova_dt
                ev["valor"] = float(novo_val)

                if novo_val > 0:
                    lista_ocasionais.append((nova_dt, d(novo_val)))

        if ids_remover:
            st.session_state["eventos_aportes_extras"] = [
                ev
                for ev in st.session_state["eventos_aportes_extras"]
                if ev["id"] not in ids_remover
            ]
            st.rerun()

        st.divider()
        lista_retiradas: list[tuple[date, Decimal]] = []
        valor_ret = st.number_input(
            "RETIRADA (R$ — VENDE AÇÕES)", min_value=0.0, value=0.0, step=100.0
        )
        if valor_ret > 0:
            data_ret = st.date_input(
                "Data da retirada",
                value=data_final,
                min_value=date(1990, 1, 1),
            )
            lista_retiradas.append((data_ret, d(valor_ret)))

        st.divider()
        reinvestir = st.checkbox("Reinvestir proventos automaticamente", value=True)
        aplicar_ir = st.checkbox(
            "Aplicar regras fiscais (JCP 15%/17,5% | DIV 2026+)", value=True
        )

    if data_inicial > data_final:
        st.warning("DATA INICIAL deve ser menor ou igual à DATA FINAL.")
        return

    info_banco = _auditar_banco_bruto(DB_PATH, ativo)
    total_pregoes_brutos_ativo = int(info_banco["precos_ticker"] or 0)
    precos_legado = buscar_precos(DB_PATH, ativo) if total_pregoes_brutos_ativo == 0 else []

    _renderizar_destaque_ativo(
        ativo=ativo,
        total_pregoes_ativo=total_pregoes_brutos_ativo or len(precos_legado),
        total_base_bruta=int(info_banco["total_precos_brutos"] or 0),
        min_data=info_banco["min_data"],  # type: ignore[arg-type]
        max_data=info_banco["max_data"],  # type: ignore[arg-type]
    )

    if int(info_banco["qtd_div"] or 0) > 0 and int(info_banco["qtd_jcp"] or 0) <= 1:
        st.warning(
            f"Auditoria fiscal ({ativo}): há {info_banco['qtd_div']} registos DIV e apenas "
            f"{info_banco['qtd_jcp']} JCP em eventos_caixa. O IRRF retido pode estar subestimado."
        )

    if total_pregoes_brutos_ativo == 0 and not precos_legado:
        st.info(
            f"O ativo **{ativo}** ainda não tem pregões em `precos_brutos` de `simulador.db`. "
            f"Ativos disponíveis na base: {', '.join(tickers_brutos) or 'nenhum'}."
        )
        return

    anos_disponiveis = _anos_precos_brutos(DB_PATH, ativo, data_inicial, data_final)
    anos_regra = sorted(
        set(
            anos_disponiveis
            if anos_disponiveis
            else list(range(data_inicial.year, data_final.year + 1))
        )
        | ({2027} if data_final.year >= 2027 else set())
    )

    ano_escolhido = st.selectbox(
        "ANO DE REFERÊNCIA (PROVENTOS ANUAL E MÉDIA MENSAL)",
        options=anos_regra,
        index=len(anos_regra) - 1,
    )

    with st.expander("APORTE MENSAL POR ANO (% DO SALÁRIO — JAN A DEZ)", expanded=True):
        col_info, col_reset = st.columns([5, 2])
        with col_info:
            st.caption(
                "Base inicial com salário mínimo oficial (2000–2026) e 2027 editável. "
                "Clique em qualquer célula para editar; use 'Gerar 13º (20/12 = 50% salário)' "
                "para recalcular os 13ºs após alterar salários."
            )
        with col_reset:
            if st.button("↩ Restaurar salários oficiais", use_container_width=True):
                st.session_state["salarios_editados"] = {}
                st.session_state["pcts_editados"] = {}
                _regenerar_13_salario(data_inicial, data_final, preservar_outros=True)
                st.rerun()

        df_anos_base = pd.DataFrame(
            [
                {
                    "ano": ano,
                    "salario_mensal": float(
                        st.session_state["salarios_editados"].get(
                            ano, _salario_oficial_ano(ano)
                        )
                    ),
                    "pct_aporte": float(
                        st.session_state["pcts_editados"].get(ano, 20.0)
                    ),
                }
                for ano in anos_regra
            ]
        )
        df_anos_edit = st.data_editor(
            df_anos_base,
            num_rows="fixed",
            use_container_width=True,
            column_config={
                "ano": st.column_config.NumberColumn("Ano", disabled=True),
                "salario_mensal": st.column_config.NumberColumn(
                    "Salário Mensal (R$)",
                    min_value=0.0,
                    step=50.0,
                    format="%.2f",
                    disabled=False,
                ),
                "pct_aporte": st.column_config.NumberColumn(
                    "% do Salário",
                    min_value=0.0,
                    max_value=100.0,
                    step=1.0,
                    format="%.1f",
                    disabled=False,
                ),
            },
            key="editor_regras_anuais",
        )
        regras_anuais: dict[int, tuple[Decimal, Decimal]] = {}
        for _, row in df_anos_edit.iterrows():
            ano_i = int(row["ano"])
            sal_f = float(row["salario_mensal"])
            pct_f = float(row["pct_aporte"])
            st.session_state["salarios_editados"][ano_i] = sal_f
            st.session_state["pcts_editados"][ano_i] = pct_f
            regras_anuais[ano_i] = (d(sal_f), d(pct_f))

    datas_5_util = gerar_datas_quinto_dia_util(data_inicial, data_final)
    with st.expander("APORTES MENSAIS CALCULADOS (5º DIA ÚTIL — AJUSTÁVEL MÊS A MÊS)", expanded=False):
        df_mensal_padrao = _gerar_grade_mensal_5_util(data_inicial, data_final, regras_anuais)
        df_mensal = st.data_editor(
            df_mensal_padrao,
            num_rows="fixed",
            use_container_width=True,
            column_config={
                "ano": st.column_config.NumberColumn("Ano", disabled=True),
                "mes": st.column_config.NumberColumn("Mês", disabled=True),
                "competencia": st.column_config.TextColumn("Competência", disabled=True),
                "data_5_util": st.column_config.TextColumn("5º Dia Útil", disabled=True),
                "valor": st.column_config.NumberColumn(
                    "Valor (R$)", min_value=0.0, step=50.0, format="%.2f"
                ),
            },
            key="editor_mensal",
        )

    aportes_5_util: dict[tuple[int, int], Decimal] = {}
    if not df_mensal.empty:
        for _, row in df_mensal.iterrows():
            val = d(row["valor"])
            if val > 0:
                aportes_5_util[(int(row["ano"]), int(row["mes"]))] = val

    if lista_ocasionais:
        resumo_ev = pd.DataFrame(
            [
                {
                    "tipo": ev["tipo"],
                    "data": ev["data"].isoformat(),
                    "valor_rs": float(ev["valor"]),
                }
                for ev in st.session_state["eventos_aportes_extras"]
                if float(ev["valor"]) > 0
            ]
        )
        if not resumo_ev.empty:
            with st.expander(f"Eventos extras ativos na simulação ({len(resumo_ev)})", expanded=False):
                st.dataframe(resumo_ev, use_container_width=True)

    try:
        resultado = simular_fluxo_realidade_bruta(
            db_path=DB_PATH,
            ticker=ativo,
            inicio=data_inicial,
            fim=data_final,
            aporte_inicial=d(aporte_inicial),
            aportes_mensais_5_util=aportes_5_util,
            aportes_ocasionais=lista_ocasionais,
            retiradas=lista_retiradas,
            ano_proventos=int(ano_escolhido),
            reinvestir_proventos=reinvestir,
            aplicar_regras_fiscais=aplicar_ir,
            datas_5_util=datas_5_util,
        )
    except ValueError as exc:
        st.error(str(exc))
        return

    media_mensal = resultado.get("media_mensal_ano")
    if media_mensal is None:
        media_mensal = (
            Decimal(str(resultado.get("proventos_ano_escolhido", "0.00"))) / Decimal("12")
        ).quantize(Decimal("0.01"))

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("QUANTIDADE DE AÇÕES (TOTAL)", _formatar_qtd_acoes(resultado["qtd_acoes"]))
    k2.metric("PROVENTOS ACUMULADOS (PERÍODO)", _formatar_brl(resultado["total_proventos_pagos"]))
    k3.metric(
        f"PROVENTOS {resultado['ano_proventos']} (MÉDIA MENSAL)",
        _formatar_brl(resultado["proventos_ano_escolhido"]),
        f"Média: {_formatar_brl(media_mensal)}/mês",
    )
    k4.metric("PATRIMÔNIO TOTAL", _formatar_brl(resultado["patrimonio_final"]))

    k5, k6, k7, k8 = st.columns(4)
    k5.metric("DESEMBOLSO REAL", _formatar_brl(resultado["total_aportado"]))
    k6.metric("RETIRADAS (VENDA AÇÕES)", _formatar_brl(resultado["total_retirado"]))
    k7.metric("IRRF RETIDO", _formatar_brl(resultado["total_irrf_retido"]))
    k8.metric("VALOR EM AÇÕES", _formatar_brl(resultado["valor_acoes"]))

    df_serie = pd.DataFrame(resultado["serie_mensal"])
    if not df_serie.empty:
        col_g1, col_g2 = st.columns(2)
        with col_g1:
            st.subheader("Evolução do Patrimônio vs. Desembolso")
            st.line_chart(
                df_serie.set_index("competencia")[["patrimonio", "desembolso_acumulado"]]
            )
        with col_g2:
            st.subheader("Quantidade de Ações (Mês a Mês)")
            st.line_chart(df_serie.set_index("competencia")[["qtd_acoes"]])

    st.subheader(f"Proventos Mensais — {resultado['ano_proventos']}")
    dist_mensal: dict[int, Decimal] = resultado["distribuicao_mensal_ano"]  # type: ignore[assignment]
    df_meses = pd.DataFrame(
        [
            {
                "mes": NOMES_MESES[m],
                "proventos_liquidos": float(dist_mensal.get(m, Decimal("0.00"))),
            }
            for m in range(1, 13)
        ]
    )
    st.bar_chart(df_meses.set_index("mes"))

    st.subheader("Consolidado Mês a Mês (Ações, Proventos, Eventos e Patrimônio)")
    st.dataframe(df_serie, use_container_width=True)

    with st.expander("Extrato completo (ledger)"):
        st.text("\n".join(resultado["ledger"]))  # type: ignore[arg-type]


if __name__ == "__main__":
    main()