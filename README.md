# DevNews

Coleta notícias, releases, projetos, tutoriais, perguntas e conteúdo de carreira sobre programação em APIs e feeds públicos, filtra por palavra-chave e exporta em Markdown e JSON.

## Estrutura

```
main.py                      código (coleta, filtros, exportação e linha de comando)
test_news.py                 testes, sem acesso à internet
config.json                  fontes, palavras-chave e limites
requirements.txt             dependências
data/                        resultados (news.md, news.json)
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
python main.py                                  # gera news.md e news.json em data/
python main.py --accumulate                     # soma a coleta ao histórico do news.json
python main.py --format json                    # um formato só: md ou json
python main.py --output data/digest             # outro nome de arquivo
python main.py --sources hackernews,github      # só essas fontes
python main.py --categories release,projeto     # só essas categorias
```

Categorias: `noticia`, `release`, `projeto`, `repositorio`, `tutorial`, `engenharia`, `carreira`, `discussao`, `pergunta`.

O `--accumulate` vale só para o JSON. O Markdown mostra sempre a última coleta e termina com o
rodapé **Fontes com falha**, com o link de cada fonte ou feed que não respondeu nessa rodada.

`GITHUB_TOKEN` (opcional) aumenta o limite da busca no GitHub:

```powershell
$env:GITHUB_TOKEN = "seu_token"
```

## Testes

```powershell
pip install pytest
pytest -q
```

## Configuração (`config.json`)

| Chave | O que faz |
|---|---|
| `keywords` | termos procurados (palavra inteira, aceita plural simples) |
| `exclude_keywords` | descarta itens que contenham esses termos |
| `search_in` | campos pesquisados: `title`, `tags`, `summary` |
| `max_age_days` | idade máxima dos itens coletados (inteiro ≥ 1, obrigatório); itens sem data são descartados |
| `sort_by` | `date` ou `score` |
| `max_items` | limite total de itens |
| `max_per_source` | limite por fonte (por feed, no RSS) |
| `max_per_author` | limite por autor (a fonte pode ficar de fora com `ignore_author_limit: true`) |
| `blocked_authors` | autores ignorados |
| `categories` | se preenchido, só essas categorias saem |
| `request_delay_seconds` | intervalo entre requisições |
| `archive_max_age_days` | dias de histórico mantidos no `news.json` (`null` = sem limite); itens sem data são podados |
| `markdown_group_by_category` | agrupa o Markdown por categoria |
| `sources` | por fonte: `enabled`, `min_score`, `filter_keywords`, `ignore_author_limit` e opções próprias |

O `min_score` do GitHub deve ser menor ou igual ao `stars:>N` de cada query, senão a busca traz
repositórios que o filtro descarta depois (um teste confere isso). No `config.json`, as palavras de
`keywords` valem para Hacker News e Lobsters: prefira termos específicos (`rest api`, `swiftui`) a
termos largos (`web`, `software`, `library`).

Chaves desconhecidas, inclusive dentro de cada fonte, geram um aviso na hora de rodar.

Para acompanhar um blog novo, adicione `{ "name": "...", "url": "..." }` em `sources.rss.feeds`.

## Execução automática

O workflow `news.yml` roda a cada 2 horas, quando o código ou a configuração mudam na `main`, e pelo botão **Run workflow** na aba Actions. Ele coleta as notícias e faz commit em `data/`. Os testes rodam no push e no botão, não no agendamento.

Para mudar a frequência, edite a linha `cron` (horário em UTC).

Como o robô faz commits, rode `git pull` antes de começar a editar.

## Códigos de saída

| Código | Significado |
|---|---|
| 0 | sucesso |
| 1 | configuração inválida ou nada coletado |
| 2 | nenhum item passou nos filtros |
| 3 | erro ao gravar (arquivo aberto em um editor, JSON corrompido) |

Falha em uma fonte ou feed não interrompe os demais: aparece no resumo do final e no rodapé do `news.md`.