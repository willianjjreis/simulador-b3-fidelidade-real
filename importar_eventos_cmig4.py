from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

DB_PATH = Path("simulador.db")


def importar_caixa_csv(csv_path: Path, db_path: Path = DB_PATH) -> int:
    inseridos = 0
    with sqlite3.connect(db_path) as conn, csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ticker = (row.get("ticker") or "CMIG4").strip().upper()
            tipo = (row.get("tipo") or "").strip().upper()
            data_com = (row.get("data_com") or "").strip()
            data_pgto = (row.get("data_pgto") or data_com).strip()
            valor_bruto = float(row["valor_bruto"])
            obs = (row.get("observacao") or "import_manual").strip()

            raw_irrf = (row.get("aliquota_irrf") or "").strip()
            if raw_irrf != "":
                aliquota_irrf = float(raw_irrf)
            else:
                aliquota_irrf = 0.15 if tipo == "JCP" else 0.0

            existe = conn.execute(
                """
                SELECT 1 FROM eventos_caixa
                WHERE ticker = ? AND tipo = ? AND data_com = ? AND data_pgto = ? AND valor_bruto = ?
                """,
                (ticker, tipo, data_com, data_pgto, valor_bruto),
            ).fetchone()
            if existe:
                continue

            conn.execute(
                """
                INSERT INTO eventos_caixa
                    (ticker, data_com, data_pgto, tipo, valor_bruto, aliquota_irrf, observacao)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ticker, data_com, data_pgto, tipo, valor_bruto, aliquota_irrf, obs),
            )
            inseridos += 1
        conn.commit()
    return inseridos


def importar_acao_csv(csv_path: Path, db_path: Path = DB_PATH) -> int:
    inseridos = 0
    with sqlite3.connect(db_path) as conn, csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ticker = (row.get("ticker") or "CMIG4").strip().upper()
            data_ex = (row.get("data_ex") or "").strip()
            tipo = (row.get("tipo") or "").strip().upper()
            fator = float(row["fator"])
            obs = (row.get("observacao") or "import_manual").strip()

            existe = conn.execute(
                """
                SELECT 1 FROM eventos_acao
                WHERE ticker = ? AND data_ex = ? AND tipo = ? AND fator = ?
                """,
                (ticker, data_ex, tipo, fator),
            ).fetchone()
            if existe:
                continue

            conn.execute(
                """
                INSERT INTO eventos_acao (ticker, data_ex, tipo, fator, observacao)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ticker, data_ex, tipo, fator, obs),
            )
            inseridos += 1
        conn.commit()
    return inseridos