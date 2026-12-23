# Garimpo

Robô que **só garimpa**: lê feeds e o Google Notícias a cada 5 minutos, descarta lixo, junta notícias
repetidas, dá uma nota e entrega ao agente do Grok por webhook. **Não usa IA nem API paga do X.**

```
coleta → descarta lixo → agrupa repetidas → nota (0-100) → urgente? envia já
                                                         → a cada 30 min: top 10 → webhook
```

## Colocar no ar (repositório público, custo zero)

1. Crie um repositório **público** no GitHub e suba estes arquivos.
2. `Settings → Secrets and variables → Actions → New repository secret`:
   - `WEBHOOK_URL` (obrigatório): a URL do webhook do agente.
   - `WEBHOOK_AUTH` (opcional): o token/segredo que o webhook exige, se houver.
   - `WEBHOOK_AUTH_HEADER` (opcional): nome do cabeçalho onde o token vai (padrão `Authorization`; ex.: `X-API-Key`).
     Erro **401** no log = falta autenticação ou ela está errada. A execução fica vermelha de propósito.
   - `USER_AGENT` (opcional): `Seu Nome seuemail@exemplo.com` (a SEC pede identificação).
3. `Settings → Actions → General → Workflow permissions` → **Read and write permissions**.
4. **Antes de ligar de verdade:** `Actions → garimpo → Run workflow` com **dry_run marcado**.
   Veja no log o que seria enviado. Nada é enviado nem salvo.
5. Desmarque o dry_run e rode uma vez manualmente; depois o agendamento (5 min) assume.

> O repositório é público: o código, a lista de fontes, os pesos e o estado (branch `state`) ficam visíveis.
> Chaves e URL do webhook ficam só nos Secrets (nunca no código).

## Frequência: disparo externo (recomendado)

O `schedule` do GitHub é "best effort" e, em repositório novo, pode rodar só de vez em quando.
Para rodar de 5 em 5 minutos de forma confiável, use um serviço de cron externo para chamar a API do GitHub:

1. GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate.
   Repository access: *Only select repositories* → este repositório. Permissions → **Actions: Read and write**.
2. Em um serviço como cron-job.org, crie um job a cada 5 minutos:
   - URL: `https://api.github.com/repos/SEU_USUARIO/SEU_REPO/actions/workflows/garimpo.yml/dispatches`
   - Método **POST**, corpo `{"ref":"main"}`
   - Cabeçalhos: `Authorization: Bearer SEU_TOKEN`, `Accept: application/vnd.github+json`,
     `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`
   - Resposta esperada: **204**.
3. O `schedule` do workflow pode ficar ligado como reserva; o `concurrency` impede execuções simultâneas.

## Rodar localmente

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # preencha WEBHOOK_URL
python -m garimpo.check_sources                 # testa todas as fontes
DEBUG=1 python -m garimpo.main --dry-run --forcar-lote   # mostra notas e o lote
python -m pytest -q tests                       # testes offline
```

## Onde mexer

| Quero... | Arquivo |
|---|---|
| Adicionar/remover site ou feed | `config/sources.yaml` |
| Adicionar palavra-chave de busca no Google Notícias | `config/keywords.yaml` → `buscas_google_news` |
| Mudar o que soma pontos / o que é lixo / o que é urgente | `config/keywords.yaml` |
| Mudar limites (nota mínima, 10 itens, 30 min, similaridade) | `config/settings.yaml` |

**Ajuste fino:** rode com `DEBUG=1` e olhe a decomposição da nota (fonte, cobertura, palavras, frescor).
O que passou e não devia → suba `nota_minima_lote` ou aumente o `bloqueio`. O que ficou de fora e devia →
aumente o peso da fonte ou adicione a palavra em `quentes`.

## Webhook: uma chamada por disparo (controle de custo)

Cada chamada ao webhook **ativa o agente e gasta crédito**. Por isso o robô faz no máximo **1 chamada
por execução**, com todas as notícias dentro:

```json
{"itens": [{"titulo": "...", "fonte": "...", "link": "...", "horario": "...", "nota": 85, "urgente": true, "resumo": "..."}]}
```

- Nos horários :00 e :30 vai o lote (até `max_itens_lote`). Urgentes vêm primeiro.
- Urgente fora desses horários também gera 1 chamada, mas só se a última foi há mais de `cooldown_urgente_min`.
- Não repete: o que é parecido com algo enviado nas últimas `memoria_enviados_horas` (ou com outro item da
  mesma chamada) é cortado (`similaridade_envio`).
- **Trava diária:** `max_chamadas_dia` limita as ativações por dia.
- Sem reenvio automático: se o webhook falhar, a próxima rodada tenta de novo; se não houver resposta em 30s,
  assume-se entregue, para não ativar o agente duas vezes.
- Se o agente rejeitar o campo `resumo`, ponha `incluir_resumo: false`.

O agente precisa estar instruído a receber essa lista: ele recebe até 10 notícias numa única ativação,
escolhe as melhores, escreve e agenda os posts.

## Filtro de tema (o que impede notícia fora de mercado de chegar ao agente)

A nota sozinha não garante assunto: fonte confiável + notícia recente já passam da nota mínima. Por isso,
**toda notícia precisa ter ao menos uma palavra de `tema_mercado`** (`keywords.yaml`) no título ou resumo;
sem isso a nota é limitada a `nota_fora_tema` e ela não sai. Fontes listadas em `fontes_tematicas`
(`settings.yaml`) dispensam o filtro. `bloqueio` + `bloqueio_extra` descartam por palavra.
Termos com `*` casam o radical (`econom*` = economia, econômico...).
O log mostra quantos eventos ficaram "fora do tema". Se barrar notícia boa, acrescente a palavra em
`tema_mercado`; se deixar passar lixo, acrescente em `bloqueio_extra`.

## Estado

`data/state.json` fica na branch `state`, sobrescrita por um único commit a cada mudança (o histórico
não cresce). Só a classe `Estado` (`garimpo/state.py`) sabe disso: para migrar a um banco externo, só ela muda.

## Limitações conhecidas

- O agendamento do GitHub é "best effort": pode atrasar ou pular execuções.
- Repositórios públicos têm o agendamento desativado após 60 dias sem atividade; se o robô parar, reative em *Actions*.
- Links marcados `CONFIRMAR` em `sources.yaml` não foram testados; use `check_sources`.
- Sem X, perde-se a velocidade de squawks; o caminho "urgente" depende de feeds oficiais e Google Notícias.
- Sites sem RSS entram via Google Notícias (`gnews_site`), que mostra título e link, não o texto.
