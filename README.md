# DevNews Scraper

Coleta notícias, releases, projetos, tutoriais, perguntas e conteúdo de carreira sobre programação em APIs e feeds públicos, filtra por palavra-chave e exporta um digest em Markdown, CSV e JSON.

## Fontes

| Fonte | Endpoint | Categoria padrão | Observação |
|---|---|---|---|
| Hacker News | API do Algolia | noticia / projeto (Show HN) / discussao (Ask HN) | 3 feeds, paginação |
| dev.to | `dev.to/api/articles` | tutorial / carreira | 10 tags em `tags` |
| TabNews | `tabnews.com.br/api/v1/contents` | noticia | estratégias `relevant` e `new` |
| Lobsters | `hottest.json` e `newest.json` | noticia / projeto / discussao | categoria pela tag `show`/`ask` |
| GitHub | Search API | repositorio | repos novos com estrelas no período |
| Stack Overflow | API do Stack Exchange | pergunta | mais votadas por tag |
| Hashnode | GraphQL `gql.hashnode.com` | tutorial | **desligado por padrão**: API paga (Pro) desde 13/05/2026 |
| Reddit | `r/<sub>/top.json` | discussao / carreira | **desligado por padrão**: bloqueia acesso anônimo (403) |
| RSS/Atom | feeds configurados | engenharia, noticia, tutorial, carreira, release | blogs técnicos e releases do GitHub |

Todas são públicas e sem chave. Pontuação não é comparável entre fontes (pontos do HN, reações do dev.to, tabcoins, estrelas...), por isso `min_score` é por fonte.

`GITHUB_TOKEN` (opcional): eleva o limite da Search API de 10 para 30 buscas por minuto.

```powershell
$env:GITHUB_TOKEN = "ghp_..."
```

## Requisitos

- Python 3.10 ou superior
- Conexão com a internet

## Instalação

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Para rodar os testes: `pip install -r requirements-dev.txt` e `pytest`.

## Executar

```powershell
python main.py
```

Gera `news.md`, `news.csv` e `news.json`.

```powershell
python main.py --format md
python main.py --output digest-hoje
python main.py --accumulate
python main.py --sources hackernews,github
python main.py --categories release,projeto
```

### Códigos de saída

| Código | Significado |
|---|---|
| 0 | Sucesso |
| 1 | Config inválida ou nenhuma fonte retornou itens (arquivos existentes mantidos) |
| 2 | Itens recebidos, mas nenhum passou nos filtros (arquivos existentes mantidos) |
| 3 | Falha ao gravar (arquivo aberto em outro programa, acervo JSON ilegível) |

Falhas parciais (uma tag, um feed, uma página) são listadas no final e não impedem a gravação.

### Acervo (`--accumulate`)

Mescla o resultado com o `news.json` existente, deduplicando pela URL normalizada. O acervo só cresce, a menos que `archive_max_age_days` esteja definido no config (ex.: `90` descarta itens com mais de 90 dias a cada rodada). Se o `news.json` existente estiver corrompido, o script aborta sem sobrescrever.

## Categorias

`noticia`, `release`, `projeto`, `repositorio`, `tutorial`, `engenharia`, `carreira`, `discussao`, `pergunta`. O digest Markdown agrupa por categoria (`markdown_group_by_category: false` desativa).

## Configuração (`config.json`)

Globais:

- `keywords`: termos procurados (palavra inteira, aceita plural simples: `api` casa `apis`).
- `exclude_keywords`: itens que casam são descartados em qualquer fonte.
- `search_in`: campos onde procurar: `title`, `tags`, `summary`.
- `max_age_days`: descarta itens mais antigos.
- `sort_by`: `date` ou `score`.
- `max_items`: limite total depois dos filtros.
- `max_per_source`: teto por fonte (por feed, no RSS). Sobrescrevível dentro de cada fonte.
- `max_per_author`: teto por autor, para evitar um autor dominar o digest.
- `blocked_authors`: autores ignorados.
- `categories`: se preenchido, só essas categorias saem.
- `request_delay_seconds`: intervalo mínimo entre requisições.
- `archive_max_age_days`: poda do acervo JSON (`null` = nunca).

Por fonte (`sources.<fonte>`): `enabled`, `min_score`, `filter_keywords`, `category` e opções próprias (`feeds`, `pages`, `tags`, `queries`, `subreddits`, `strategies`).

Quando há limites, os itens de maior pontuação de cada fonte ficam; a ordenação final segue `sort_by`.

Ordem do pipeline: filtros (autor, categoria, `min_score`, idade, exclusões, keywords) → deduplicação → limites → ordenação → `max_items`. A deduplicação vem depois dos filtros para que o `min_score` de uma fonte não esconda a versão de outra. URLs são normalizadas (sem `utm_*`, `www` ou barra final) e a duplicata de outra fonte aparece como "também em".

## Adicionar uma fonte

1. Crie `fetch_xxx(ctx, cfg)` em `scraper.py` retornando uma lista de `make_item(...)`. Use `ctx.attempt(rótulo, função)` em cada requisição para que uma falha não derrube o resto.
2. Registre em `FETCHERS` e em `SOURCE_NAMES`.
3. Adicione `"xxx": { "enabled": true, "min_score": 0 }` em `sources`.

Para blogs e releases não precisa código: acrescente `{ "name": "...", "url": "...", "category": "..." }` em `sources.rss.feeds`.

## Limitações

Usa apenas endpoints públicos, com intervalo entre requisições, retry com backoff em 429/5xx e `User-Agent` identificado. Não rode em loop. Confira os termos de uso de cada fonte antes de republicar conteúdo. Endpoints de Hashnode, Reddit e feeds de terceiros mudam ou bloqueiam sem aviso; erros aparecem no resumo final. O Reddit bloqueia requisições anônimas (403); para tentar, defina `sources.reddit.enabled` como `true` — no primeiro 403 o script ignora os demais subreddits. Conteúdo em português já vem do TabNews. O Hashnode tornou a API GraphQL paga: para acompanhar blogs específicos de lá, use o RSS de cada um (`https://<blog>.hashnode.dev/rss.xml`) em `sources.rss.feeds`.