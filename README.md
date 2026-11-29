# DevNews Scraper

Coleta notícias de desenvolvimento em APIs públicas, filtra por palavra-chave e exporta um digest em Markdown, CSV e JSON.

## Fontes

| Fonte | Endpoint | Observação |
|---|---|---|
| Hacker News | API do Algolia (`hn.algolia.com`) | Notícias de tech em geral |
| dev.to | `dev.to/api/articles` | Filtra por tags (`devto_tags`) |
| TabNews | `tabnews.com.br/api/v1/contents` | Conteúdo em português |
| Lobsters | `lobste.rs/hottest.json` | Menos ruído que o HN |

Todas são APIs públicas, sem chave. Pontuação não é comparável entre fontes (pontos do HN, reações do dev.to, tabcoins do TabNews), por isso `min_score` é configurado por fonte.

## Requisitos

- Python 3.10 ou superior
- Conexão com a internet

## Instalação

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Executar

```powershell
python main.py
```

Gera `news.md`, `news.csv` e `news.json`.

```powershell
python main.py --format md
python main.py --output digest-hoje
python main.py --accumulate
```

`--accumulate` mescla o resultado com o `news.json` existente, sem duplicar URLs. Rodando todo dia, o arquivo vira um acervo.

## Configuração (`config.json`)

- `keywords`: termos procurados (palavra inteira).
- `search_in`: campos onde procurar: `title`, `tags`.
- `max_age_days`: descarta itens mais antigos que isso.
- `sort_by`: `date` ou `score`.
- `max_items`: limite total depois do filtro.
- `devto_tags`: tags consultadas no dev.to.
- `sources.<fonte>.enabled`: liga/desliga a fonte.
- `sources.<fonte>.min_score`: pontuação mínima.
- `sources.<fonte>.filter_keywords`: se `false`, a fonte ignora `keywords` (útil pra dev.to e TabNews, que já são temáticos).

## Adicionar uma fonte

1. Crie `fetch_xxx(session, config)` em `scraper.py` que retorne uma lista de `make_item(...)`.
2. Registre em `FETCHERS` e em `SOURCE_NAMES`.
3. Adicione `"xxx": { "enabled": true, "min_score": 0 }` em `sources`.

## Limitações

Os projetos usam apenas endpoints públicos e respeitam um intervalo entre requisições. Não rode em loop. Confira os termos de uso de cada fonte antes de republicar conteúdo.
