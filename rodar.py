from __future__ import annotations

from datetime import date
from pathlib import Path

from banco import importar_csvs_para_banco, listar_tickers, resolver_pasta_ticker
from simulador import simular_db


def main() -> None:
    raiz = Path(__file__).parent
    pasta_dados = raiz / "data"
    db_path = raiz / "simulador.db"
    ticker = "BBAS3"

    origem_bbas = resolver_pasta_ticker(pasta_dados, ticker)
    precos_csv = origem_bbas / "precos.csv"
    if not precos_csv.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {precos_csv}")

    contadores = importar_csvs_para_banco(
        db_path=db_path,
        pasta_dados=pasta_dados,
        ticker=ticker,
        substituir_ticker=True,
    )
    print(f"Importado para {db_path.name} [{ticker}]: {contadores}")
    print(f"Tickers no banco: {listar_tickers(db_path)}")

    inicio = date(2024, 1, 1)
    fim = date.today()

    for reinvestir in (True, False):
        res = simular_db(
            db_path=db_path,
            ticker=ticker,
            inicio=inicio,
            fim=fim,
            reinvestir_proventos=reinvestir,
            modo_compra="inteiro",
            base_provento_no_dia="abertura",
        )
        print("=" * 60)
        print(f"TICKER: {ticker} | REINVESTIR PROVENTOS: {reinvestir} | MODO: inteiro")
        print(f"Total aportado:         R$ {res['total_aportado']:.2f}")
        print(f"Proventos pagos:        R$ {res['total_proventos_pagos']:.2f}")
        print(f"Proventos pendentes:     R$ {res['proventos_pendentes_pagamento']:.2f}")
        print(f"Qtd ações final:        {res['qtd_acoes']}")
        print(f"Valor em ações:         R$ {res['valor_acoes']:.2f}")
        print(f"Caixa proventos:        R$ {res['caixa_proventos_nao_reaplicado']:.2f}")
        print(f"Caixa aportes:          R$ {res['caixa_aportes']:.2f}")
        print(f"Patrimônio liquidado:   R$ {res['patrimonio_final']:.2f}")
        print(f"Patrimônio c/ penden.:  R$ {res['patrimonio_com_pendentes']:.2f}")
        if res.get("aportes_fora_janela"):
            print(f"Aportes fora da janela: {res['aportes_fora_janela']}")
        print("-" * 60)
        for linha in res["ledger"]:
            print(" ", linha)


if __name__ == "__main__":
    main()