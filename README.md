# Job Scraper

Agregador simples de vagas públicas, com filtros configuráveis e exportação CSV/TXT.

## Requisitos

- Python 3.10 ou superior
- Conexão com a internet

## Instalação

No terminal, dentro da pasta do projeto:

```bash
python -m venv .venv
```

Ative o ambiente virtual:

**Windows (PowerShell):**
```powershell
.venv\Scripts\Activate.ps1
```

**Windows (CMD):**
```bat
.venv\Scripts\activate.bat
```

Instale a dependência:

```bash
pip install -r requirements.txt
```

## Executar

Gera CSV e TXT:

```bash
python main.py
```

Somente CSV:

```bash
python main.py --format csv
```

Somente TXT:

```bash
python main.py --format txt
```

Escolher o nome dos arquivos:

```bash
python main.py --output vagas-bh
```

Os resultados serão gravados em `results.csv` e `results.txt` por padrão.

## Personalizar a pesquisa

Edite `config.json`:

- `keywords`: termos procurados no título e na descrição.
- `locations`: localidades aceitas.
- `include_remote`: inclui vagas remotas mesmo que a localidade não corresponda.
- `sources`: ativa ou desativa cada fonte.

Exemplo:

```json
{
  "keywords": ["javascript", "frontend", "html", "css"],
  "locations": ["belo horizonte", "minas gerais"],
  "include_remote": true,
  "sources": {
    "arbeitnow": true,
    "remotive": true
  }
}
```

## Fontes e limitações

A versão inicial consulta as APIs públicas do Arbeitnow e da Remotive. A Remotive é voltada a vagas remotas; o Arbeitnow agrega vagas internacionais. Portanto, a cobertura de vagas presenciais em Belo Horizonte pode ser limitada.

Este projeto não acessa contas, não contorna autenticação, CAPTCHA ou bloqueios e não garante que todas as vagas estejam ativas. Confira a publicação e os requisitos no site de origem antes de se candidatar. Respeite os termos de uso e limites de cada fonte.
