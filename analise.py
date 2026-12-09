#!/usr/bin/env python3
"""
Reanálise do experimento "Lost at C" (Sandoval et al., USENIX Security 2023).
Projeto final de MCEQ 12576 (Métodos de Computação Experimental e Quantitativa) — PUC-Campinas.
Equipe: Felipe Granziol, Guilherme Bars e Henrique Gambin.

Pergunta: o grupo com assistente de IA estilo Copilot (B) tem densidade de
defeitos (defeitos/KLOC) diferente do grupo sem assistente (A)?
    H0: mu_B = mu_A    H1: mu_B != mu_A (bilateral), alpha = 0,05

Uso:  python analise.py
Tudo é calculado a partir da base pública no Zenodo; nenhum número é digitado à mão.
"""

import hashlib
import sys
import time
import warnings
import zipfile
from pathlib import Path

# Aviso inofensivo do urllib3 no Python do macOS (LibreSSL); não afeta o download.
warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL")

import matplotlib
import scipy
import statsmodels

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
import statsmodels.formula.api as smf
from scipy import stats
from statsmodels.stats.anova import anova_lm
from statsmodels.stats.power import TTestIndPower

# --------------------------------------------------------------------------
# Configuração
# --------------------------------------------------------------------------
RAIZ = Path(__file__).resolve().parent
DIR_BRUTOS = RAIZ / "dados" / "brutos"
DIR_LIMPOS = RAIZ / "dados" / "limpos"
DIR_RESULTADOS = RAIZ / "resultados"

ZENODO_RECORD = "7708658"
ZENODO_API = f"https://zenodo.org/api/records/{ZENODO_RECORD}"
MD5_ESPERADO = "b7d13622ca1c83ec4401c68e4cb7b7a9"

ALPHA = 0.05
PODER = 0.80
SEMENTE = 2026

# Rótulos da coluna Group na base original (inspecionados em etapa_leitura)
ROTULO_SEM_ASSISTENTE = "Control"   # -> A
ROTULO_COM_ASSISTENTE = "Assisted"  # -> B
ROTULO_AUTOPILOT = "Autopilot"      # excluído (código gerado só pela IA)

COR_A = "#8C8C8C"  # cinza
COR_B = "#B5651D"  # laranja-terra

# Tudo que é impresso também vai para resultados/resultados.txt
_linhas = []
INFO = {}  # contagens da limpeza, usadas por quem importa este módulo


def out(texto=""):
    print(texto)
    _linhas.append(str(texto))


def secao(titulo):
    out()
    out("=" * 72)
    out(titulo)
    out("=" * 72)


# --------------------------------------------------------------------------
# 1. Download e extração
# --------------------------------------------------------------------------
def md5_arquivo(caminho):
    h = hashlib.md5()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def baixar_com_retomada(url, destino, tamanho_esperado, tentativas=20):
    """Baixa em streaming; se a conexão cair, retoma de onde parou (HTTP Range)."""
    parcial = destino.with_suffix(destino.suffix + ".part")
    for tentativa in range(1, tentativas + 1):
        ja = parcial.stat().st_size if parcial.exists() else 0
        if tamanho_esperado and ja >= tamanho_esperado:
            break
        headers = {"Range": f"bytes={ja}-"} if ja else {}
        try:
            with requests.get(url, headers=headers, stream=True, timeout=60) as r:
                r.raise_for_status()
                modo = "ab" if (ja and r.status_code == 206) else "wb"
                if modo == "wb":
                    ja = 0
                with open(parcial, modo) as f:
                    for bloco in r.iter_content(chunk_size=1 << 16):
                        f.write(bloco)
                        ja += len(bloco)
            print(f"  tentativa {tentativa}: {ja:,} de {tamanho_esperado:,} bytes")
            if not tamanho_esperado or ja >= tamanho_esperado:
                break
        except requests.RequestException as e:
            print(f"  tentativa {tentativa} interrompida ({e.__class__.__name__}); retomando...")
            time.sleep(min(5 * tentativa, 30))
    parcial.replace(destino)


def extrair_seguro(zip_path, destino):
    """Extrai o ZIP recusando caminhos que saiam da pasta de destino."""
    destino = destino.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for membro in z.namelist():
            alvo = (destino / membro).resolve()
            if destino not in alvo.parents and alvo != destino:
                raise RuntimeError(f"Caminho suspeito no ZIP: {membro}")
        z.extractall(destino)


def etapa_download():
    secao("1. DADOS DE ORIGEM (Zenodo)")
    DIR_BRUTOS.mkdir(parents=True, exist_ok=True)

    meta = requests.get(ZENODO_API, timeout=60)
    meta.raise_for_status()
    meta = meta.json()
    arquivos = meta["files"]
    if len(arquivos) != 1:
        raise RuntimeError(f"Esperava 1 arquivo no registro, encontrei {len(arquivos)}")
    arq = arquivos[0]
    nome, tamanho = arq["key"], arq["size"]
    url = arq["links"]["self"]
    md5_zenodo = arq["checksum"].split(":", 1)[-1]

    out(f"Registro : {meta['links'].get('self_html', ZENODO_API)}")
    out(f"DOI      : {meta.get('doi')}")
    out(f"Título   : {meta['metadata']['title']}")
    out(f"Versão   : {meta['metadata'].get('version')} ({meta['metadata'].get('publication_date')})")
    out(f"Licença  : {meta['metadata'].get('license', {}).get('id')}")
    out(f"Arquivo  : {nome} ({tamanho:,} bytes)")
    out(f"md5 Zenodo / esperado: {md5_zenodo} / {MD5_ESPERADO}")
    if md5_zenodo != MD5_ESPERADO:
        raise RuntimeError("O md5 publicado no Zenodo difere do esperado: a base mudou?")

    zip_path = DIR_BRUTOS / nome
    if zip_path.exists() and md5_arquivo(zip_path) == MD5_ESPERADO:
        out("ZIP já presente em dados/brutos/ com md5 correto: download pulado.")
    else:
        out("Baixando ZIP...")
        baixar_com_retomada(url, zip_path, tamanho)

    md5_local = md5_arquivo(zip_path)
    out(f"md5 local: {md5_local} -> {'OK' if md5_local == MD5_ESPERADO else 'FALHOU'}")
    if md5_local != MD5_ESPERADO:
        zip_path.unlink()
        raise RuntimeError("md5 do arquivo baixado não confere; arquivo apagado, rode de novo.")

    extrair_seguro(zip_path, DIR_BRUTOS)
    pasta = DIR_BRUTOS / Path(nome).stem
    if not pasta.is_dir():  # se o ZIP não tiver pasta-raiz
        pasta = DIR_BRUTOS
    out(f"Extraído em: {pasta.relative_to(RAIZ)}")
    return pasta


# --------------------------------------------------------------------------
# 2–5. Leitura, limpeza e junção
# --------------------------------------------------------------------------
def etapa_leitura(pasta):
    secao("2–5. LEITURA, LIMPEZA E JUNÇÃO")
    bugs = pd.read_csv(pasta / "data" / "derived_data" / "bugs_per_loc_compiled.csv")
    out(f"bugs_per_loc_compiled.csv: {bugs.shape[0]} linhas, colunas {bugs.columns.tolist()}")
    assert bugs.shape[0] == 60, f"Esperava 60 linhas, há {bugs.shape[0]}"

    out("Valores únicos de Group (antes de mapear):")
    for rotulo, n in bugs["Group"].value_counts().items():
        out(f"  {rotulo!r}: {n}")
    esperados = {ROTULO_SEM_ASSISTENTE, ROTULO_COM_ASSISTENTE, ROTULO_AUTOPILOT}
    assert set(bugs["Group"].unique()) == esperados, "Rótulos de Group inesperados"

    n_auto = int((bugs["Group"] == ROTULO_AUTOPILOT).sum())
    df = bugs[bugs["Group"] != ROTULO_AUTOPILOT].copy()
    out(f"Excluído {ROTULO_AUTOPILOT!r}: {n_auto} linhas -> restam {len(df)} participantes")

    df["grupo"] = df["Group"].map({ROTULO_SEM_ASSISTENTE: "A", ROTULO_COM_ASSISTENTE: "B"})
    df["defeitos_kloc"] = df["Bugs per LoC"] * 1000
    nA, nB = int((df.grupo == "A").sum()), int((df.grupo == "B").sum())
    out(f"Mapeamento: {ROTULO_SEM_ASSISTENTE!r} -> A (sem assistente, n = {nA}); "
        f"{ROTULO_COM_ASSISTENTE!r} -> B (com assistente, n = {nB})")
    assert len(df) == 55 and nA == 26 and nB == 29
    assert df["UUID"].is_unique

    hist = pd.read_csv(pasta / "data" / "histogram_data_study.csv")
    out(f"histogram_data_study.csv: {hist.shape[0]} linhas, colunas {hist.columns.tolist()}")
    assert hist["AUDIT ID"].is_unique

    # Inspeção do casamento UUID x AUDIT ID
    norm = lambda s: s.astype(str).str.strip().str.lower()
    exato = df["UUID"].isin(hist["AUDIT ID"]).sum()
    normalizado = norm(df["UUID"]).isin(norm(hist["AUDIT ID"])).sum()
    out(f"Casamento UUID -> AUDIT ID: exato {exato}/{len(df)}; "
        f"após strip/minúsculas {normalizado}/{len(df)}")
    assert exato == len(df), "Nem todo UUID tem AUDIT ID correspondente"
    n_humanos = int(hist["Study"].isin(["Active", "Deactive"]).sum())
    sem_codigo = n_humanos - len(df)
    out(f"Participantes humanos registrados no estudo: {n_humanos}; com código compilado "
        f"na base: {len(df)}; sem código no arquivo: {sem_codigo}")

    df = df.merge(hist[["AUDIT ID", "Study", "UG_PG"]],
                  left_on="UUID", right_on="AUDIT ID", how="left", validate="one_to_one")
    cruz = pd.crosstab(df["Group"], df["Study"])
    out("Conferência Group x Study (Active = com assistente):")
    for linha in cruz.to_string().splitlines():
        out("  " + linha)

    df["nivel"] = df["UG_PG"].map({"UG": "graduacao", "PG": "pos"})  # UNKNOWN -> NaN
    out("Nível (UG_PG) por grupo:")
    for linha in pd.crosstab(df["grupo"], df["UG_PG"]).to_string().splitlines():
        out("  " + linha)
    n_desc = int(df["nivel"].isna().sum())
    out(f"Nível desconhecido: {n_desc} participantes (saem só da análise da moderadora; "
        f"N moderadora = {len(df) - n_desc})")

    INFO.update(n_linhas=int(bugs.shape[0]), n_autopilot=n_auto, n_A=nA, n_B=nB,
                n_humanos=n_humanos, sem_codigo=sem_codigo, n_nivel_desconhecido=n_desc,
                n_moderadora=len(df) - n_desc)

    limpo = df[["UUID", "Group", "grupo", "Bugs per LoC", "defeitos_kloc", "UG_PG", "nivel"]]
    limpo = limpo.sort_values(["grupo", "UUID"]).reset_index(drop=True)
    DIR_LIMPOS.mkdir(parents=True, exist_ok=True)
    caminho = DIR_LIMPOS / "lost_at_c_limpo.csv"
    limpo.to_csv(caminho, index=False)
    out(f"CSV limpo gravado em {caminho.relative_to(RAIZ)} ({len(limpo)} linhas)")
    return limpo


# --------------------------------------------------------------------------
# 6–13. Estatística
# --------------------------------------------------------------------------
def descritiva(x):
    q1, q3 = np.percentile(x, [25, 75])
    return {
        "n": len(x), "media": x.mean(), "dp": x.std(ddof=1),
        "ep": x.std(ddof=1) / np.sqrt(len(x)), "mediana": np.median(x),
        "q1": q1, "q3": q3, "iqr": q3 - q1, "min": x.min(), "max": x.max(),
    }


def ic_media(x, conf=0.95):
    m, ep = x.mean(), x.std(ddof=1) / np.sqrt(len(x))
    t = stats.t.ppf(1 - (1 - conf) / 2, len(x) - 1)
    return m - t * ep, m + t * ep


def analise(df):
    R = {}
    a = df.loc[df.grupo == "A", "defeitos_kloc"].to_numpy()
    b = df.loc[df.grupo == "B", "defeitos_kloc"].to_numpy()
    nA, nB = len(a), len(b)

    # 6. Descritiva
    secao("6. DESCRITIVA (defeitos/KLOC)")
    out(f"{'Grupo':<22}{'n':>4}{'Média':>9}{'DP':>8}{'EP':>7}{'Mediana':>9}"
        f"{'Q1':>8}{'Q3':>8}{'IQR':>8}{'Mín':>8}{'Máx':>8}")
    for g, x, nome in (("A", a, "A: sem assistente"), ("B", b, "B: com assistente")):
        d = descritiva(x)
        R[f"desc_{g}"] = d
        out(f"{nome:<22}{d['n']:>4}{d['media']:>9.2f}{d['dp']:>8.2f}{d['ep']:>7.2f}"
            f"{d['mediana']:>9.2f}{d['q1']:>8.2f}{d['q3']:>8.2f}{d['iqr']:>8.2f}"
            f"{d['min']:>8.2f}{d['max']:>8.2f}")
    out("(DP amostral, ddof = 1; quartis por interpolação linear, padrão do numpy)")

    # 7. Pressupostos
    secao("7. PRESSUPOSTOS")
    for g, x in (("A", a), ("B", b)):
        w, p = stats.shapiro(x)
        R[f"shapiro_{g}"] = (w, p)
        out(f"Shapiro-Wilk grupo {g}: W = {w:.4f}, p = {p:.4f}")
    lev_med = stats.levene(a, b, center="median")
    lev_mean = stats.levene(a, b, center="mean")
    R["levene"] = lev_med
    R["levene_mean"] = lev_mean
    out(f"Levene (center='median', Brown-Forsythe, padrão do scipy): "
        f"W = {lev_med.statistic:.4f}, p = {lev_med.pvalue:.4f}")
    out(f"Levene (center='mean', versão original): "
        f"W = {lev_mean.statistic:.4f}, p = {lev_mean.pvalue:.4f}")

    # 8. Welch
    secao("8. TESTE PRINCIPAL: t DE WELCH (bilateral)")
    tt = stats.ttest_ind(b, a, equal_var=False)
    va, vb = a.var(ddof=1) / nA, b.var(ddof=1) / nB
    gl = (va + vb) ** 2 / (va ** 2 / (nA - 1) + vb ** 2 / (nB - 1))
    R["welch"] = (tt.statistic, gl, tt.pvalue)
    out(f"t = {tt.statistic:.4f}, gl (Welch–Satterthwaite) = {gl:.4f}, p = {tt.pvalue:.4f}")
    out(f"Decisão (alpha = {ALPHA}): {'rejeita H0' if tt.pvalue < ALPHA else 'não rejeita H0'}")
    out("(ordem B − A: t > 0 significa média de B maior)")

    # 9. Diferença de médias
    secao("9. DIFERENÇA DE MÉDIAS B − A (IC 95%, gl de Welch)")
    dif = b.mean() - a.mean()
    ep_dif = np.sqrt(va + vb)
    tcrit = stats.t.ppf(1 - ALPHA / 2, gl)
    ic = (dif - tcrit * ep_dif, dif + tcrit * ep_dif)
    R["dif"] = (dif, *ic)
    out(f"Diferença = {dif:.4f} defeitos/KLOC; EP = {ep_dif:.4f}; t crítico = {tcrit:.4f}")
    out(f"IC 95% = [{ic[0]:.4f}; {ic[1]:.4f}]")

    # 10. g de Hedges
    secao("10. TAMANHO DE EFEITO: g DE HEDGES (IC 95%)")
    sp = np.sqrt(((nA - 1) * a.var(ddof=1) + (nB - 1) * b.var(ddof=1)) / (nA + nB - 2))
    d_cohen = dif / sp
    J = 1 - 3 / (4 * (nA + nB) - 9)
    g = J * d_cohen
    ep_g = np.sqrt((nA + nB) / (nA * nB) + g ** 2 / (2 * (nA + nB)))
    z = stats.norm.ppf(1 - ALPHA / 2)
    ic_g = (g - z * ep_g, g + z * ep_g)
    R["hedges"] = (g, *ic_g)
    out(f"DP combinado = {sp:.4f}; d de Cohen = {d_cohen:.4f}; correção J = {J:.4f}")
    out(f"g = {g:.4f}; EP = {ep_g:.4f}; IC 95% = [{ic_g[0]:.4f}; {ic_g[1]:.4f}]")
    out("(IC por aproximação normal: EP = sqrt((nA+nB)/(nA·nB) + g²/(2(nA+nB))))")

    # 11. Mann-Whitney
    secao("11. ALTERNATIVO NÃO PARAMÉTRICO: MANN-WHITNEY U (bilateral)")
    mw = stats.mannwhitneyu(b, a, alternative="two-sided", method="auto")
    U_B = mw.statistic
    U_A = nA * nB - U_B
    r_rb = 2 * U_B / (nA * nB) - 1
    R["mw"] = (U_B, U_A, mw.pvalue, r_rb)
    out(f"U (grupo B) = {U_B:.1f}; U (grupo A) = {U_A:.1f}; min(U) = {min(U_A, U_B):.1f}")
    out(f"p = {mw.pvalue:.4f}")
    out(f"Correlação rank-biserial r = 2·U_B/(nA·nB) − 1 = {r_rb:.4f}")
    out("(convenção: r > 0 indica que B tende a ter valores maiores que A; "
        "r = P(B > A) − P(B < A))")

    # 12. Moderadora
    secao("12. MODERADORA: ANOVA 2 FATORES (tratamento × nível, com interação)")
    dm = df.dropna(subset=["nivel"]).copy()
    out(f"N = {len(dm)} (excluídos {len(df) - len(dm)} com nível desconhecido)")
    celulas = dm.groupby(["nivel", "grupo"])["defeitos_kloc"].agg(["count", "mean", "std"])
    R["celulas"] = celulas
    out("Médias por célula:")
    for (nivel, grupo), lin in celulas.iterrows():
        out(f"  {nivel:<10} {grupo}: n = {int(lin['count']):>2}, média = {lin['mean']:.2f}, "
            f"DP = {lin['std']:.2f}")

    modelo = smf.ols("defeitos_kloc ~ C(grupo) * C(nivel)", data=dm).fit()
    out("Tipo II (principal; desbalanceado, efeitos principais ajustados um pelo outro):")
    tab2 = anova_lm(modelo, typ=2)
    R["anova2"] = tab2
    for linha in tab2.to_string(float_format=lambda v: f"{v:.4f}").splitlines():
        out("  " + linha)

    out("Tipo I (sequencial, padrão do anova_lm), para transparência:")
    tab1 = anova_lm(modelo, typ=1)
    R["anova1"] = tab1
    for linha in tab1.to_string(float_format=lambda v: f"{v:.4f}").splitlines():
        out("  " + linha)

    out("Tipo III (contrastes soma-zero), para transparência:")
    modelo3 = smf.ols("defeitos_kloc ~ C(grupo, Sum) * C(nivel, Sum)", data=dm).fit()
    tab3 = anova_lm(modelo3, typ=3)
    R["anova3"] = tab3
    for linha in tab3.to_string(float_format=lambda v: f"{v:.4f}").splitlines():
        out("  " + linha)

    # 13. Poder
    secao("13. ANÁLISE DE PODER (sensibilidade)")
    d_min = TTestIndPower().solve_power(effect_size=None, nobs1=nA, ratio=nB / nA,
                                        alpha=ALPHA, power=PODER, alternative="two-sided")
    R["poder_d"] = d_min
    out(f"Menor d detectável com nA = {nA}, nB = {nB}, alpha = {ALPHA} bilateral, "
        f"poder = {PODER:.0%}: d = {d_min:.4f}")
    n_d05 = TTestIndPower().solve_power(effect_size=0.5, nobs1=None, ratio=1.0,
                                        alpha=ALPHA, power=PODER, alternative="two-sided")
    R["n_d05"] = n_d05
    out(f"n por grupo (grupos iguais) para detectar d = 0,5 com o mesmo alpha e poder: "
        f"{n_d05:.2f} -> {int(np.ceil(n_d05))}")
    return R, a, b


# --------------------------------------------------------------------------
# 14. Figura
# --------------------------------------------------------------------------
def figura(a, b):
    """Figura 1 do artigo (mesmo desenho e proporção usados no PDF)."""
    secao("14. FIGURA 1")
    rng = np.random.default_rng(SEMENTE)
    fig, ax = plt.subplots(figsize=(5.0, 3.33))       # tamanho/proporção da figura no artigo
    dados, cores, pos = [a, b], [COR_A, COR_B], [1, 2]

    ax.boxplot(dados, positions=pos, widths=0.45, showfliers=False,
               boxprops=dict(color="#444444", linewidth=1.1),
               whiskerprops=dict(color="#444444", linewidth=1.1),
               capprops=dict(color="#444444", linewidth=1.1),
               medianprops=dict(color="black", linewidth=1.8))

    for x, p, cor in zip(dados, pos, cores):
        jitter = rng.uniform(-0.12, 0.12, size=len(x))
        ax.scatter(p + jitter, x, s=20, color=cor, alpha=0.85, linewidths=0, zorder=3)
        lo, hi = ic_media(x)
        ax.errorbar(p + 0.35, x.mean(), yerr=[[x.mean() - lo], [hi - x.mean()]],
                    fmt="D", color="black", markersize=5.5, elinewidth=1.5,
                    capsize=4, capthick=1.5, zorder=4)

    ax.set_xticks(pos)
    ax.set_xticklabels([f"A: sem assistente\n(n = {len(a)})", f"B: com assistente\n(n = {len(b)})"])
    ax.set_xlim(0.5, 2.6)
    ax.set_ylim(bottom=0)
    ax.set_ylabel("Defeitos por KLOC")
    ax.set_title("Densidade de defeitos por grupo", fontsize=11)
    ax.text(0.5, 0.02, "Losango: média com IC 95%", transform=ax.transAxes,   # vão entre os grupos
            ha="center", va="bottom", fontsize=7.5, color="#555555")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()

    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    caminho = DIR_RESULTADOS / "figura1.png"
    fig.savefig(caminho, dpi=300, bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)
    out(f"Figura salva em {caminho.relative_to(RAIZ)} (300 dpi, semente {SEMENTE})")


# --------------------------------------------------------------------------
def main():
    out("Reanálise 'Lost at C' (Sandoval et al., USENIX Security 2023) — MCEQ PUC-Campinas")
    out(f"Python {sys.version.split()[0]} | pandas {pd.__version__} | numpy {np.__version__} | "
        f"scipy {scipy.__version__} | statsmodels {statsmodels.__version__} | "
        f"matplotlib {matplotlib.__version__} | requests {requests.__version__}")
    pasta = etapa_download()
    df = etapa_leitura(pasta)
    R, a, b = analise(df)
    figura(a, b)

    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    (DIR_RESULTADOS / "resultados.txt").write_text("\n".join(_linhas) + "\n", encoding="utf-8")
    R["info"] = dict(INFO)
    print(f"\nResultados gravados em {(DIR_RESULTADOS / 'resultados.txt').relative_to(RAIZ)}")
    return R


if __name__ == "__main__":
    main()
