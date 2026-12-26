from __future__ import annotations

import argparse
import csv
import inspect
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yfinance as yf

import banco as banco_mod

RAIZ = Path(__file__).parent
DB_PADRAO = RAIZ / "simulador.db"

CATALOGO_PADRAO_B3: list[str] = [
    "BBAS3",
    "ITUB4",
    "PETR4",
    "VALE3",
    "BBSE3",
    "TAEE11",
    "EGIE3",
    "ABEV3",
    "WEGE3",
    "BBDC4",
    "ITSA4",
]


def _normalizar_ticker_yahoo(ticker_b3: str) -> str:
    limpo = ticker_b3.strip().upper()
    if limpo.endswith(".SA"):
        return limpo
    return f"{limpo}.SA"


def _normalizar_ticker_b3(ticker_b3: str) -> str:
    limpo = ticker_b3.strip().upper()
    return limpo[:-3] if limpo.endswith(".SA") else limpo


def _data_iso(valor: Any) -> str:
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    return str(valor).strip()[:10]


def _escrever_csv(caminho: Path, cabecalho: list[str], linhas: list[list[Any]]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(cabecalho)
        writer.writerows(linhas)


def _garantir_colunas_compativeis_em_csvs(destino: Path) -> None:
    mapeamentos_data = [
        ("precos.csv", "data_pregao"),
        ("eventos_caixa.csv", "data_com"),
        ("eventos_acao.csv", "data_ex"),
        ("aportes.csv", "data_aporte"),
    ]
    for nome_csv, col_origem in mapeamentos_data:
        caminho = destino / nome_csv
        if not caminho.exists():
            continue
        with caminho.open("r", newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        if not rows:
            continue
        header = rows[0]
        if "data" not in header and col_origem in header:
            idx = header.index(col_origem)
            novo_header = [*header, "data"]
            novas_linhas = [novo_header]
            for r in rows[1:]:
                if not r:
                    continue
                dt_val = r[idx] if idx < len(r) else ""
                novas_linhas.append([*r, dt_val])
            _escrever_csv(caminho, novas_linhas[0], novas_linhas[1:])

    acoes_csv = destino / "eventos_acao.csv"
    if acoes_csv.exists():
        with acoes_csv.open("r", newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        if rows:
            header = rows[0]
            if "fator_qtd" not in header and "fator" in header:
                idx_fator = header.index("fator")
                novo_header = [*header, "fator_qtd"]
                novas_linhas = [novo_header]
                for r in rows[1:]:
                    if not r:
                        continue
                    fator_val = r[idx_fator] if idx_fator < len(r) else "1"
                    novas_linhas.append([*r, fator_val])
                _escrever_csv(acoes_csv, novas_linhas[0], novas_linhas[1:])


def _chamar_importador_banco(
    pasta_destino: Path,
    db_path: Path,
    ticker_b3: str,
) -> None:
    _garantir_colunas_compativeis_em_csvs(pasta_destino)

    candidatos = [
        "importar_csvs_para_banco",
        "importar_csv_para_banco",
        "importar_dados_csv",
    ]
    func = None
    for nome in candidatos:
        if hasattr(banco_mod, nome):
            func = getattr(banco_mod, nome)
            break

    if func is None:
        raise AttributeError(
            "Nenhuma função de importação CSV encontrada em banco.py "
            "(esperado: importar_csvs_para_banco)."
        )

    sig = inspect.signature(func)
    params = list(sig.parameters.keys())
    kwargs: dict[str, Any] = {}

    nomes_pasta = {
        "pasta",
        "pasta_csv",
        "pasta_dados",
        "pasta_destino",
        "diretorio",
        "dir_csv",
    }
    nomes_db = {"db_path", "caminho_db", "banco_path", "db"}
    nomes_ticker = {"ticker", "ticker_b3", "ativo"}

    for nome in params:
        if nome in nomes_pasta:
            kwargs[nome] = pasta_destino
        elif nome in nomes_db:
            kwargs[nome] = db_path
        elif nome in nomes_ticker:
            kwargs[nome] = ticker_b3

    for nome, param in sig.parameters.items():
        if param.default is inspect.Parameter.empty and nome not in kwargs:
            if nome in nomes_pasta:
                kwargs[nome] = pasta_destino
            elif nome in nomes_db:
                kwargs[nome] = db_path
            elif nome in nomes_ticker:
                kwargs[nome] = ticker_b3

    if kwargs:
        try:
            func(**kwargs)
            return
        except TypeError:
            pass

    if len(params) >= 2:
        func(pasta_destino, db_path)
    elif len(params) == 1:
        func(pasta_destino)
    else:
        func()


def coletar_ativo(
    ticker_b3: str = "BBAS3",
    inicio: str = "2000-01-01",
    fim: str = "2026-12-24",
    pasta_destino: Path | None = None,
    sobrescrever_eventos_caixa: bool = False,
    importar_no_banco: bool = True,
    db_path: Path = DB_PADRAO,
) -> dict[str, int]:
    ticker_limpo = _normalizar_ticker_b3(ticker_b3)
    ticker_yf = _normalizar_ticker_yahoo(ticker_limpo)
    destino = pasta_destino or (RAIZ / "data" / ticker_limpo)
    destino.mkdir(parents=True, exist_ok=True)

    yf_ticker = yf.Ticker(ticker_yf)
    hist = yf_ticker.history(start=inicio, end=fim, auto_adjust=False)

    linhas_precos: list[list[Any]] = []
    if hist is not None and not hist.empty:
        for idx, row in hist.iterrows():
            dt_str = _data_iso(idx)
            close_val = row.get("Close")
            if close_val is None or close_val != close_val:
                continue
            linhas_precos.append(
                [ticker_limpo, dt_str, f"{float(close_val):.4f}", dt_str]
            )

    _escrever_csv(
        destino / "precos.csv",
        ["ticker", "data_pregao", "close_bruto", "data"],
        linhas_precos,
    )

    csv_caixa = destino / "eventos_caixa.csv"
    linhas_caixa: list[list[Any]] = []
    if sobrescrever_eventos_caixa or not csv_caixa.exists():
        dividends = yf_ticker.dividends
        if dividends is not None and not dividends.empty:
            for idx, val in dividends.items():
                dt_str = _data_iso(idx)
                if dt_str < inicio or dt_str > fim:
                    continue
                if val is None or val != val or float(val) <= 0:
                    continue
                linhas_caixa.append(
                    [
                        ticker_limpo,
                        dt_str,
                        dt_str,
                        "DIV",
                        f"{float(val):.4f}",
                        "0",
                        dt_str,
                    ]
                )
        _escrever_csv(
            csv_caixa,
            [
                "ticker",
                "data_com",
                "data_pagamento",
                "tipo",
                "valor_por_acao",
                "aliquota_retencao",
                "data",
            ],
            linhas_caixa,
        )
    else:
        with csv_caixa.open("r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            cab = next(reader, None)
            if cab is not None:
                linhas_caixa = [r for r in reader if r]

    csv_acao = destino / "eventos_acao.csv"
    linhas_acao: list[list[Any]] = []
    splits = yf_ticker.splits
    if splits is not None and not splits.empty:
        for idx, val in splits.items():
            dt_str = _data_iso(idx)
            if dt_str < inicio or dt_str > fim:
                continue
            if val is None or val != val or float(val) <= 0:
                continue
            fator_fmt = f"{float(val):.6f}"
            linhas_acao.append(
                [ticker_limpo, dt_str, "SPLIT", fator_fmt, dt_str, fator_fmt]
            )
    _escrever_csv(
        csv_acao,
        ["ticker", "data_ex", "tipo", "fator", "data", "fator_qtd"],
        linhas_acao,
    )

    csv_aportes = destino / "aportes.csv"
    if not csv_aportes.exists():
        _escrever_csv(
            csv_aportes,
            ["ticker", "data_aporte", "valor", "origem", "data"],
            [],
        )
    with csv_aportes.open("r", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        cab = next(reader, None)
        linhas_aportes = [r for r in reader if r] if cab is not None else []

    if importar_no_banco:
        if hasattr(banco_mod, "inicializar_banco"):
            banco_mod.inicializar_banco(db_path)
        _chamar_importador_banco(destino, db_path, ticker_limpo)

    return {
        "precos": len(linhas_precos),
        "eventos_acao": len(linhas_acao),
        "eventos_caixa": len(linhas_caixa),
        "aportes": len(linhas_aportes),
    }


def coletar_lote(
    tickers: list[str],
    inicio: str = "2000-01-01",
    fim: str = "2026-12-24",
    sobrescrever_eventos_caixa: bool = False,
    db_path: Path = DB_PADRAO,
    pausa_segundos: float = 0.8,
) -> dict[str, dict[str, int]]:
    resultados: dict[str, dict[str, int]] = {}
    for i, t in enumerate(tickers):
        limpo = _normalizar_ticker_b3(t)
        resultados[limpo] = coletar_ativo(
            ticker_b3=limpo,
            inicio=inicio,
            fim=fim,
            pasta_destino=RAIZ / "data" / limpo,
            sobrescrever_eventos_caixa=sobrescrever_eventos_caixa,
            importar_no_banco=True,
            db_path=db_path,
        )
        if i < len(tickers) - 1 and pausa_segundos > 0:
            time.sleep(pausa_segundos)
    return resultados


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Coleta histórica B3 para simulador.db")
    parser.add_argument("ticker", nargs="?", default="BBAS3")
    parser.add_argument("--inicio", default="2000-01-01")
    parser.add_argument("--fim", default="2026-12-24")
    parser.add_argument(
        "--tickers",
        nargs="+",
        help="Coleta múltiplos tickers em sequência (ex: --tickers BBAS3 ITUB4 PETR4 VALE3)",
    )
    parser.add_argument(
        "--catalogo",
        action="store_true",
        help="Coleta todos os tickers do catálogo padrão B3",
    )
    parser.add_argument(
        "--sobrescrever-caixa",
        action="store_true",
        help="Sobrescreve eventos_caixa.csv com os dados recém-coletados",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    if args.catalogo:
        lista = CATALOGO_PADRAO_B3
    elif args.tickers:
        lista = args.tickers
    else:
        lista = [args.ticker]

    if len(lista) == 1:
        t = _normalizar_ticker_b3(lista[0])
        resumo = coletar_ativo(
            ticker_b3=t,
            inicio=args.inicio,
            fim=args.fim,
            pasta_destino=RAIZ / "data" / t,
            sobrescrever_eventos_caixa=args.sobrescrever_caixa,
            importar_no_banco=True,
            db_path=DB_PADRAO,
        )
        print(
            f"Coleta histórica concluída para {t} ({args.inicio} até {args.fim}): {resumo}"
        )
    else:
        resumos = coletar_lote(
            tickers=lista,
            inicio=args.inicio,
            fim=args.fim,
            sobrescrever_eventos_caixa=args.sobrescrever_caixa,
            db_path=DB_PADRAO,
        )
        for t, res in resumos.items():
            print(f"{t}: {res}")