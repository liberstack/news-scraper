# DevNews

Coleta notícias, releases, projetos, tutoriais, perguntas e conteúdo de carreira sobre programação em APIs e feeds públicos, filtra por palavra-chave e exporta em Markdown, CSV, Excel e JSON.

## Estrutura

```
main.py                      código (coleta, filtros, exportação e linha de comando)
test_news.py                 testes, sem acesso à internet
config.json                  fontes, palavras-chave e limites
requirements.txt             dependências
data/                        resultados (news.md, news.csv, news.xlsx, news.json)
.github/workflows/news.yml   execução automática no GitHub Actions
```

## Fontes

Hacker News, dev.to, TabNews, Lobsters, GitHub, Stack Overflow e feeds RSS/Atom (blogs técnicos e releases). Nenhuma exige chave.

## Instalação

Requer Python 3.10 ou superior. No PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

No Linux ou Mac, ative com `source .venv/bin/activate`.

## Uso

```powershell
python main.py                                  # gera os quatro arquivos em data/
python main.py --accumulate                     # soma a coleta ao histórico do news.json
python main.py --format xlsx                    # um formato só: md, csv, xlsx ou json
python main.py --output data/digest             # outro nome de arquivo
python main.py --sources hackernews,github      # só essas fontes
python main.py --categories release,projeto     # só essas categorias
```

Categorias: `noticia`, `release`, `projeto`, `repositorio`, `tutorial`, `engenharia`, `carreira`, `discussao`, `pergunta`.

O `--accumulate` vale só para o JSON. Os outros formatos mostram sempre a última coleta.

`GITHUB_TOKEN` (opcional) aumenta o limite da busca no GitHub:

```powershell
$env:GITHUB_TOKEN = "seu_token"
```

## Testes

```powershell
pytest -q
```

## Configuração (`config.json`)

| Chave | O que faz |
|---|---|
| `keywords` | termos procurados (palavra inteira, aceita plural simples) |
| `exclude_keywords` | descarta itens que contenham esses termos |
| `search_in` | campos pesquisados: `title`, `tags`, `summary` |
| `max_age_days` | idade máxima dos itens coletados |
| `sort_by` | `date` ou `score` |
| `max_items` | limite total de itens |
| `max_per_source` | limite por fonte (por feed, no RSS) |
| `max_per_author` | limite por autor |
| `blocked_authors` | autores ignorados |
| `categories` | se preenchido, só essas categorias saem |
| `request_delay_seconds` | intervalo entre requisições |
| `archive_max_age_days` | dias de histórico mantidos no `news.json` (`null` = sem limite) |
| `markdown_group_by_category` | agrupa o Markdown por categoria |
| `sources` | por fonte: `enabled`, `min_score`, `filter_keywords` e opções próprias |

Para acompanhar um blog novo, adicione `{ "name": "...", "url": "..." }` em `sources.rss.feeds`.

## Execução automática

O workflow `news.yml` roda a cada 2 horas, quando o código ou a configuração mudam na `main`, e pelo botão **Run workflow** na aba Actions. Ele executa os testes, coleta as notícias e faz commit em `data/`.

Para mudar a frequência, edite a linha `cron` (horário em UTC).

Como o robô faz commits, rode `git pull` antes de começar a editar.

## Códigos de saída

| Código | Significado |
|---|---|
| 0 | sucesso |
| 1 | configuração inválida ou nada coletado |
| 2 | nenhum item passou nos filtros |
| 3 | erro ao gravar (arquivo aberto no Excel, JSON corrompido) |

Falha em uma fonte ou feed não interrompe os demais: aparece no resumo do final.