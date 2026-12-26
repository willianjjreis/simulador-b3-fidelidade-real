from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path


def d(valor: str | float | int | Decimal) -> Decimal:
    return Decimal(str(valor))


def parse_data(texto: str) -> date:
    return date.fromisoformat(texto.strip())


@dataclass
class EventoAcao:
    data_ex: date
    tipo: str
    fator_qtd: Decimal


@dataclass
class EventoCaixa:
    data_com: date
    data_pagamento: date
    tipo: str
    valor_por_acao: Decimal
    aliquota_retencao: Decimal


def conectar(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def inicializar_banco(db_path: Path) -> None:
    conn = conectar(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS precos (
                    ticker TEXT NOT NULL,
                    data_pregao TEXT NOT NULL,
                    close_bruto TEXT NOT NULL,
                    PRIMARY KEY (ticker, data_pregao)
                );

                CREATE TABLE IF NOT EXISTS eventos_acao (
                    ticker TEXT NOT NULL,
                    data_ex TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    fator_qtd TEXT NOT NULL,
                    PRIMARY KEY (ticker, data_ex, tipo)
                );

                CREATE TABLE IF NOT EXISTS eventos_caixa (
                    ticker TEXT NOT NULL,
                    data_com TEXT NOT NULL,
                    data_pagamento TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    valor_por_acao TEXT NOT NULL,
                    aliquota_retencao TEXT NOT NULL,
                    PRIMARY KEY (ticker, data_com, data_pagamento, tipo)
                );

                CREATE TABLE IF NOT EXISTS aportes (
                    ticker TEXT NOT NULL,
                    data_aporte TEXT NOT NULL,
                    valor TEXT NOT NULL,
                    PRIMARY KEY (ticker, data_aporte)
                );
                """
            )
    finally:
        conn.close()


def resolver_pasta_ticker(pasta_dados: Path, ticker: str) -> Path:
    subpasta = pasta_dados / ticker.strip().upper()
    if subpasta.exists() and (subpasta / "precos.csv").exists():
        return subpasta
    return pasta_dados


def importar_csvs_para_banco(
    db_path: Path,
    pasta_dados: Path,
    ticker: str = "ATIVO",
    substituir_ticker: bool = False,
) -> dict[str, int]:
    inicializar_banco(db_path)
    ticker_norm = ticker.strip().upper()
    origem = resolver_pasta_ticker(pasta_dados, ticker_norm)
    contadores = {"precos": 0, "eventos_acao": 0, "eventos_caixa": 0, "aportes": 0}

    conn = conectar(db_path)
    try:
        with conn:
            if substituir_ticker:
                conn.execute("DELETE FROM precos WHERE ticker = ?", (ticker_norm,))
                conn.execute("DELETE FROM eventos_acao WHERE ticker = ?", (ticker_norm,))
                conn.execute("DELETE FROM eventos_caixa WHERE ticker = ?", (ticker_norm,))
                conn.execute("DELETE FROM aportes WHERE ticker = ?", (ticker_norm,))

            arq_precos = origem / "precos.csv"
            if arq_precos.exists():
                with arq_precos.open(newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        dt = parse_data(row["data"]).isoformat()
                        preco = d(row["close_bruto"])
                        if preco <= 0:
                            raise ValueError(f"Preço inválido em {dt}: {preco}")
                        conn.execute(
                            """
                            INSERT INTO precos (ticker, data_pregao, close_bruto)
                            VALUES (?, ?, ?)
                            ON CONFLICT(ticker, data_pregao) DO UPDATE SET
                                close_bruto = excluded.close_bruto
                            """,
                            (ticker_norm, dt, str(preco)),
                        )
                        contadores["precos"] += 1

            arq_ev_acao = origem / "eventos_acao.csv"
            if arq_ev_acao.exists():
                with arq_ev_acao.open(newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        dt_ex = parse_data(row["data_ex"]).isoformat()
                        tipo = row["tipo"].strip().upper()
                        fator = d(row["fator_qtd"])
                        if fator <= 0:
                            raise ValueError(f"Fator inválido em {dt_ex}: {fator}")
                        conn.execute(
                            """
                            INSERT INTO eventos_acao (ticker, data_ex, tipo, fator_qtd)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(ticker, data_ex, tipo) DO UPDATE SET
                                fator_qtd = excluded.fator_qtd
                            """,
                            (ticker_norm, dt_ex, tipo, str(fator)),
                        )
                        contadores["eventos_acao"] += 1

            arq_ev_caixa = origem / "eventos_caixa.csv"
            if arq_ev_caixa.exists():
                with arq_ev_caixa.open(newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        dt_com_obj = parse_data(row["data_com"])
                        dt_pgto_obj = parse_data(row["data_pagamento"])
                        tipo = row["tipo"].strip().upper()
                        valor = d(row["valor_por_acao"])
                        aliq = d(row["aliquota_retencao"])
                        if valor < 0:
                            raise ValueError(f"Valor de provento negativo em {dt_com_obj}: {valor}")
                        if not (Decimal("0") <= aliq < Decimal("1")):
                            raise ValueError(f"Alíquota inválida em {dt_com_obj}: {aliq}")
                        conn.execute(
                            """
                            INSERT INTO eventos_caixa (
                                ticker, data_com, data_pagamento, tipo, valor_por_acao, aliquota_retencao
                            )
                            VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(ticker, data_com, data_pagamento, tipo) DO UPDATE SET
                                valor_por_acao = excluded.valor_por_acao,
                                aliquota_retencao = excluded.aliquota_retencao
                            """,
                            (
                                ticker_norm,
                                dt_com_obj.isoformat(),
                                dt_pgto_obj.isoformat(),
                                tipo,
                                str(valor),
                                str(aliq),
                            ),
                        )
                        contadores["eventos_caixa"] += 1

            arq_aportes = origem / "aportes.csv"
            if arq_aportes.exists():
                agrupados: dict[str, Decimal] = {}
                with arq_aportes.open(newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        dt = parse_data(row["data_aporte"]).isoformat()
                        val = d(row["valor"])
                        if val < 0:
                            raise ValueError(f"Aporte negativo não permitido em {dt}: {val}")
                        agrupados[dt] = agrupados.get(dt, Decimal("0")) + val
                for dt, total_dt in agrupados.items():
                    conn.execute(
                        """
                        INSERT INTO aportes (ticker, data_aporte, valor)
                        VALUES (?, ?, ?)
                        ON CONFLICT(ticker, data_aporte) DO UPDATE SET
                            valor = excluded.valor
                        """,
                        (ticker_norm, dt, str(total_dt)),
                    )
                    contadores["aportes"] += 1
    finally:
        conn.close()

    return contadores


def listar_tickers(db_path: Path) -> list[str]:
    if not db_path.exists():
        return []
    conn = conectar(db_path)
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT ticker FROM (
                SELECT ticker FROM precos
                UNION
                SELECT ticker FROM eventos_acao
                UNION
                SELECT ticker FROM eventos_caixa
                UNION
                SELECT ticker FROM aportes
            ) ORDER BY ticker
            """
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def buscar_precos(db_path: Path, ticker: str) -> dict[date, Decimal]:
    ticker_norm = ticker.strip().upper()
    conn = conectar(db_path)
    try:
        rows = conn.execute(
            "SELECT data_pregao, close_bruto FROM precos WHERE ticker = ? ORDER BY data_pregao",
            (ticker_norm,),
        ).fetchall()
    finally:
        conn.close()
    return {parse_data(dt): d(preco) for dt, preco in rows}


def buscar_eventos_acao(db_path: Path, ticker: str) -> list[EventoAcao]:
    ticker_norm = ticker.strip().upper()
    conn = conectar(db_path)
    try:
        rows = conn.execute(
            "SELECT data_ex, tipo, fator_qtd FROM eventos_acao WHERE ticker = ? ORDER BY data_ex",
            (ticker_norm,),
        ).fetchall()
    finally:
        conn.close()
    return [EventoAcao(parse_data(dt), tipo, d(fator)) for dt, tipo, fator in rows]


def buscar_eventos_caixa(db_path: Path, ticker: str) -> list[EventoCaixa]:
    ticker_norm = ticker.strip().upper()
    conn = conectar(db_path)
    try:
        rows = conn.execute(
            """
            SELECT data_com, data_pagamento, tipo, valor_por_acao, aliquota_retencao
            FROM eventos_caixa
            WHERE ticker = ?
            ORDER BY data_com, data_pagamento
            """,
            (ticker_norm,),
        ).fetchall()
    finally:
        conn.close()
    return [
        EventoCaixa(parse_data(com), parse_data(pgto), tipo, d(val), d(aliq))
        for com, pgto, tipo, val, aliq in rows
    ]


def buscar_aportes(db_path: Path, ticker: str) -> dict[date, Decimal]:
    ticker_norm = ticker.strip().upper()
    conn = conectar(db_path)
    try:
        rows = conn.execute(
            "SELECT data_aporte, valor FROM aportes WHERE ticker = ? ORDER BY data_aporte",
            (ticker_norm,),
        ).fetchall()
    finally:
        conn.close()
    return {parse_data(dt): d(val) for dt, val in rows}