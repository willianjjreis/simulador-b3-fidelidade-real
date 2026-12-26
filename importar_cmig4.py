import csv, sqlite3
from pathlib import Path
raiz = Path(".")
raw_caixa = raiz / "cmig4_caixa_raw.csv"
clean_caixa = raiz / "cmig4_caixa_limpo.csv"
linhas, vistas = [], set()
with raw_caixa.open("r", encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        t = (row.get("ticker") or "CMIG4").strip().upper()
        dc = (row.get("data_com") or "").strip()[:10]
        dp = (row.get("data_pgto") or dc).strip()[:10]
        tp = (row.get("tipo") or "").strip().upper()
        vb = (row.get("valor_bruto") or "").strip().replace(",", ".")
        ir = (row.get("aliquota_irrf") or "0").strip().replace(",", ".")
        obs = " ".join((row.get("observacao") or "").split())
        k = (t, dc, dp, tp, vb)
        if not dc or not vb or k in vistas: continue
        vistas.add(k)
        linhas.append([t, dc, dp, tp, vb, ir, obs])
with clean_caixa.open("w", encoding="utf-8", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker","data_com","data_pgto","tipo","valor_bruto","aliquota_irrf","observacao"])
    w.writerows(linhas)
with sqlite3.connect(raiz / "simulador.db") as conn:
    conn.execute("DELETE FROM eventos_caixa WHERE ticker = ?", ("CMIG4",))
    conn.executemany("INSERT INTO eventos_caixa (ticker,data_com,data_pgto,tipo,valor_bruto,aliquota_irrf,observacao) VALUES (?,?,?,?,?,?,?)", linhas)
    conn.commit()
print("Importados:", len(linhas))