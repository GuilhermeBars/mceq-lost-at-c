# Reanálise do experimento "Lost at C": assistente de IA e densidade de defeitos

Repositório de reprodutibilidade do projeto final da disciplina **MCEQ 12576 – Métodos de Computação Experimental e Quantitativa** (Engenharia de Software, PUC-Campinas), ministrada pelos profs. Wemerson D. Parreira e Leonardo N. Ferreira.

**Equipe:** Felipe Granziol, Guilherme Bars e Henrique Gambin.

**Vídeo de apresentação:** <https://www.youtube.com/watch?v=NlsEIFze9EI> (9:54)

Reanalisamos os dados públicos do estudo com usuários de Sandoval et al., *Lost at C: A User Study on the Security Implications of Large Language Model Code Assistants* (USENIX Security 2023).

## Pergunta de pesquisa

Um assistente de IA no estilo Copilot (Codex, `code-cushman-001`) muda a densidade de defeitos (**defeitos por mil linhas de código, defeitos/KLOC**) do código C entregue por estudantes? Em outras palavras: o grupo que programou com o assistente (**B**) difere do grupo que programou sem ele (**A**)?

- **H0:** μB = μA
- **H1:** μB ≠ μA (bilateral)
- **α = 0,05**

**Variável dependente:** `Bugs per LoC × 1000` (defeitos/KLOC), calculada sobre o código que compilou.
**Variável independente:** grupo (A = `Control`, sem assistente; B = `Assisted`, com assistente).
**Moderadora:** nível do participante (graduação × pós-graduação).

## Origem dos dados

| Item | Valor |
|---|---|
| Repositório | Zenodo, <https://zenodo.org/records/7708658> |
| DOI | [10.5281/zenodo.7708658](https://doi.org/10.5281/zenodo.7708658) |
| Título | *Lost at C: Data from the Security-focused User Study* |
| Versão | v0.2 (publicada em 07/03/2023) |
| Licença | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Arquivo | `llm-user-study-for-security-data-full.zip` (~4,6 MB) |
| md5 | `b7d13622ca1c83ec4401c68e4cb7b7a9` |
| Data de acesso | 11/11/2026 |

Os dados brutos **não** ficam no repositório: `analise.py` baixa o ZIP pela API do Zenodo, confere o md5 e o extrai em `dados/brutos/`, pasta listada no `.gitignore`. Os arquivos usados são:

- `data/derived_data/bugs_per_loc_compiled.csv`: colunas `Group`, `UUID` e `Bugs per LoC`, 60 linhas;
- `data/histogram_data_study.csv`: colunas `AUDIT ID` e `UG_PG`, com o nível de cada participante.

### Limpeza

1. Excluímos o grupo `Autopilot` (5 linhas), cujo código foi gerado só pela IA, sem participante humano. Restam 55 participantes: 26 em A (`Control`) e 29 em B (`Assisted`).
2. VD = `Bugs per LoC × 1000`.
3. Juntamos o nível pelo identificador: `UUID` = `AUDIT ID`. O casamento é exato para os 55 participantes, e a coluna `Study` confirma os grupos (`Active` = `Assisted`, `Deactive` = `Control`).
4. Os 2 participantes com `UG_PG = UNKNOWN` saem **apenas** da análise da moderadora, que fica com N = 53.

## Estrutura das pastas

```
.
├── README.md            # este arquivo
├── requirements.txt     # versões fixadas das bibliotecas
├── analise.py           # pipeline completo: download → limpeza → análises → figura
├── .gitignore
├── dados/
│   ├── brutos/          # gerada pelo script (ZIP do Zenodo + extração); fora do git
│   └── limpos/
│       └── lost_at_c_limpo.csv   # 55 participantes, VD e nível
└── resultados/
    ├── resultados.txt   # todos os números (o mesmo texto mostrado no terminal)
    └── figura1.png      # boxplot por grupo + média com IC 95% (300 dpi)
```

## O que o script calcula

1. Descritiva por grupo: n, média, DP, erro padrão, mediana, quartis e IQR.
2. Pressupostos: Shapiro-Wilk em cada grupo e teste de Levene (centrado na mediana, padrão do SciPy; a versão centrada na média também é reportada).
3. **Teste principal:** t de Welch bilateral (`scipy.stats.ttest_ind(..., equal_var=False)`), com t, gl de Welch–Satterthwaite e p.
4. Diferença de médias B − A com IC 95% (gl de Welch).
5. g de Hedges com IC 95% (aproximação normal do erro padrão).
6. Alternativo não paramétrico: Mann-Whitney U bilateral, com U, p e correlação rank-biserial. Convenção: U é o do grupo B e r = 2·U_B/(nA·nB) − 1, de modo que r > 0 indica que B tende a valores maiores.
7. Moderadora: ANOVA de dois fatores, tratamento × nível com interação (`statsmodels` `ols` + `anova_lm`). A soma de quadrados Tipo II é a principal; os Tipos I e III também são reportados, porque o delineamento é desbalanceado.
8. Análise de poder (sensibilidade): o menor d detectável com nA = 26, nB = 29, α = 0,05 bilateral e poder de 80% (`TTestIndPower`).
9. Figura 1: boxplot com os pontos individuais (jitter com semente fixa `np.random.default_rng(2026)`) e um losango com a média e o IC 95% ao lado de cada caixa.

## Como reexecutar

Requisitos: Python 3.9 a 3.12 e acesso à internet (só na primeira execução, para baixar a base).

```bash
git clone https://github.com/GuilhermeBars/mceq-lost-at-c.git
cd mceq-lost-at-c
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python analise.py
```

O script:

1. consulta `https://zenodo.org/api/records/7708658`, encontra o link do ZIP, baixa (retomando se a conexão cair), confere o md5 e extrai em `dados/brutos/`. Se o ZIP já estiver lá com o md5 correto, o download é pulado;
2. grava `dados/limpos/lost_at_c_limpo.csv`;
3. grava `resultados/resultados.txt` e `resultados/figura1.png` e mostra todos os resultados no terminal.

Todos os números do artigo saem deste script; nenhum valor é digitado à mão. A única aleatoriedade, o jitter dos pontos na figura, usa semente fixa.

## Licença

A base de dados é de Sandoval et al. e é redistribuída pelo Zenodo sob CC BY-SA 4.0. Este repositório contém apenas código e resultados derivados, que seguem a mesma licença (CC BY-SA 4.0).

## Referência

Sandoval, G.; Pearce, H.; Nys, T.; Karri, R.; Garg, S.; Dolan-Gavitt, B. *Lost at C: A User Study on the Security Implications of Large Language Model Code Assistants*. In: 32nd USENIX Security Symposium, 2023.
