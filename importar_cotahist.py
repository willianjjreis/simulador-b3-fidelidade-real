from __future__ import annotations

import sqlite3
import zipfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

RAIZ = Path(__file__).parent
DB_PATH = RAIZ / "simulador.db"


def criar_tabela_bruta(db_path: Path = DB_PATH) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS precos_brutos (
                ticker TEXT NOT NULL,
                data TEXT NOT NULL,
                abertura TEXT NOT NULL,
                maxima TEXT NOT NULL,
                minima TEXT NOT NULL,
                fechamento TEXT NOT NULL,
                volume TEXT NOT NULL,
                mercado TEXT NOT NULL DEFAULT '010',
                PRIMARY KEY (ticker, data, mercado)
            )
            """
        )
        conn.commit()


def _parse_preco_cotahist(campo: str) -> str:
    valor = Decimal(campo.strip()) / Decimal("100")
    return str(valor.quantize(Decimal("0.01")))


def _processar_linhas(
    linhas,
    tickers_alvo: set[str] | None,
    incluir_fracionario: bool = False,
) -> list[tuple[str, str, str, str, str, str, str, str]]:
    registros: list[tuple[str, str, str, str, str, str, str, str]] = []
    mercados_validos = {"010", "020"} if incluir_fracionario else {"010"}
    codbdi_validos = {"02", "96"} if incluir_fracionario else {"02"}

    for raw in linhas:
        linha = raw.decode("latin-1") if isinstance(raw, bytes) else raw
        if len(linha) < 245 or linha[0:2] != "01":
            continue

        codbdi = linha[10:12].strip()
        if codbdi not in codbdi_validos:
            continue

        tpmerc = linha[24:27].strip()
        if tpmerc not in mercados_validos:
            continue

        ticker = linha[12:24].strip().upper()
        if tickers_alvo and ticker not in tickers_alvo:
            continue

        data_str = linha[2:10]
        try:
            data_iso = datetime.strptime(data_str, "%Y%m%d").date().isoformat()
        except ValueError:
            continue

        abertura = _parse_preco_cotahist(linha[56:69])
        maxima = _parse_preco_cotahist(linha[69:82])
        minima = _parse_preco_cotahist(linha[82:95])
        fechamento = _parse_preco_cotahist(linha[108:121])
        volume = _parse_preco_cotahist(linha[170:188])

        registros.append(
            (ticker, data_iso, abertura, maxima, minima, fechamento, volume, tpmerc)
        )

    return registros


def importar_arquivo_cotahist(
    caminho_arquivo: Path,
    tickers: list[str] | None = None,
    incluir_fracionario: bool = False,
    db_path: Path = DB_PATH,
) -> int:
    criar_tabela_bruta(db_path)
    tickers_alvo = (
        {t.strip().upper().replace(".SA", "") for t in tickers} if tickers else None
    )

    if caminho_arquivo.suffix.lower() == ".zip":
        with zipfile.ZipFile(caminho_arquivo, "r") as zf:
            nomes_txt = [
                n
                for n in zf.namelist()
                if not n.endswith("/")
                and (
                    n.lower().endswith(".txt")
                    or Path(n).name.upper().startswith("COTAHIST")
                )
            ]
            if not nomes_txt:
                raise ValueError(
                    f"Nenhum arquivo COTAHIST encontrado em {caminho_arquivo}. Conteúdo: {zf.namelist()}"
                )
            with zf.open(nomes_txt[0], "r") as f:
                registros = _processar_linhas(f, tickers_alvo, incluir_fracionario)
    else:
        with caminho_arquivo.open("r", encoding="latin-1") as f:
            registros = _processar_linhas(f, tickers_alvo, incluir_fracionario)

    if not registros:
        return 0

    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            """
            INSERT OR REPLACE INTO precos_brutos
                (ticker, data, abertura, maxima, minima, fechamento, volume, mercado)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            registros,
        )
        conn.commit()

    return len(registros)


def _preparar_pasta_cotahist(pasta: Path) -> None:
    if pasta.exists() and not pasta.is_dir():
        backup = RAIZ / "_backup_legado"
        backup.mkdir(parents=True, exist_ok=True)
        destino = backup / "cotahist_arquivo"
        pasta.replace(destino)
        print(f"Aviso: '{pasta}' era um arquivo e foi movido para '{destino}'.")
    pasta.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    pasta_cotahist = RAIZ / "data" / "cotahist"
    _preparar_pasta_cotahist(pasta_cotahist)

    ativos = ["BBAS3", "CMIG4", "PETR4", "VALE3", "ITUB4", "TAEE11", "BBSE3"]
    arquivos = sorted(
        {
            p
            for ext in ("*.ZIP", "*.zip", "*.TXT", "*.txt")
            for p in pasta_cotahist.glob(ext)
        },
        key=lambda p: p.name.lower(),
    )

    if not arquivos:
        print(f"Nenhum arquivo COTAHIST encontrado em {pasta_cotahist}")
    else:
        total = 0
        for arq in arquivos:
            qtd = importar_arquivo_cotahist(arq, tickers=ativos)
            print(f"{arq.name}: {qtd} pregões brutos importados.")
            total += qtd
        print(f"Total geral gravado em precos_brutos: {total}")