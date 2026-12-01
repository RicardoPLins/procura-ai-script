# Triagem de artigos para a RSL (multimodal e agêntico)

O `nova_triagem.py` faz a triagem por **título + resumo** dos artigos de uma Revisão Sistemática da Literatura sobre
arquiteturas, frameworks, padrões e taxonomias para sistemas multimodais e agênticos baseados em IA.

Ele aplica, em **modo rigoroso**, os critérios do `novo-prompt.md`. As regras são só Python (expressões regulares e
contagens): o script não usa Claude, API nem login, não tem custo e sempre dá o mesmo resultado para a mesma entrada.
Não é preciso rodar uma triagem por título antes, porque o script recebe a planilha bruta e avalia todas as linhas.

---

## Critérios, em resumo

**Inclusão (IC).** Para ser `yes`, o artigo precisa:

- estar em inglês (IC5);
- usar dados ou modelos multimodais, ou LLM/agentes (IC7);
- ter a arquitetura descrita ou proposta (IC8);
- apresentar arquitetura, framework, padrão, taxonomia ou métrica (IC1), discutir engenharia ou arquitetura (IC2),
  ser uma revisão (IC3) ou um sistema multimodal com recuperação (IC9).

O artigo também precisa cumprir os requisitos de evidência de um dos cinco arquétipos, que viram o código do `yes`:

- **A**: estudo secundário (survey, review, taxonomia);
- **B**: agentes, ou um LLM orquestrador de ferramentas e modelos;
- **C**: framework, plataforma ou arquitetura de sistema;
- **D**: RAG multimodal;
- **E**: framework ou sistema multimodal.

**Exclusão (EC e códigos `no`).**

| Código | Motivo |
|---|---|
| `N0` | Não está em inglês ou não é artigo |
| `NIC7` | Sem dados multimodais, LLM ou agentes ("multimodal" em sentido não computacional) |
| `NIC1` | Só benchmark, dataset, avaliação, segurança ou técnica estreita |
| `EC1` | Modelo de ML puro (rede, perda, treino), sem contribuição de sistema |
| `EC2` | Só aplicação em um domínio, sem insight arquitetural |
| `EC5` | Só proposta conceitual, sem implementação nem validação |
| `NIC8` | Propõe algo, mas não descreve a arquitetura |
| `EC3` | Duplicata (mesmo título) |

Um artigo plausível que não cumpre todos os requisitos de um arquétipo, nem tem motivo claro de exclusão, fica
`maybe` (`M`).

O ano de publicação (IC6/EC4) não é verificado, porque a filtragem por ano já foi feita antes.

Os critérios completos e os requisitos de cada arquétipo estão no `novo-prompt.md`.

---

## Como rodar

O script precisa só de Python 3.8 ou mais recente; não há nada para instalar.

```bash
# testar um artigo avulso
python3 nova_triagem.py --titulo "Agent S: An Open Agentic Framework" --resumo "We present Agent S ..."

# conferir quantos artigos serão avaliados (não classifica nem grava)
python3 nova_triagem.py 0-16milartigos.csv --simular

# rodar com os 50 primeiros artigos; grava só esses 50 no CSV
python3 nova_triagem.py 0-16milartigos.csv --amostra 50 --so-avaliados -o amostra.csv

# rodar tudo
python3 nova_triagem.py 0-16milartigos.csv -o nova_triagem.csv
```

**Entrada.** É um CSV com as colunas `title` e `abstract`. Se as colunas tiverem outros nomes, use as opções abaixo.

**Saída.** É a mesma planilha, com estas colunas no fim:

| Coluna | Conteúdo |
|---|---|
| `duplicado_de` | Para duplicatas (`EC3`), a primeira ocorrência do título |
| `abstract_classification` | `yes`, `no` ou `maybe` |
| `abstract_code` | `A` a `E` para `yes`; `M` para `maybe`; um código da tabela acima para `no` |
| `abstract_ic` | Critérios de inclusão atendidos |
| `abstract_ec` | Critérios de exclusão aplicados |
| `abstract_justificativa` | Por que o artigo recebeu essa classificação. Para `maybe`, indica o arquétipo mais próximo e os requisitos que faltaram |
| `final_classification` | Decisão final |
| `criterios_decisivos` | Resumo do que decidiu: o arquétipo ou o motivo da exclusão, e os IC e EC |

**Opções.**

| Opção | Efeito |
|---|---|
| `-o, --saida` | CSV de saída (padrão: `<entrada>_nova_triagem.csv`) |
| `--amostra N` | Avalia só os **N primeiros** artigos da planilha |
| `--so-avaliados` | Grava no CSV só as linhas avaliadas |
| `--simular` | Mostra só as contagens, sem classificar nem gravar |
| `--titulo`, `--resumo` | Testa um único artigo e mostra o resultado no terminal |
| `--coluna-titulo`, `--coluna-resumo`, `--coluna-key`, `--coluna-idioma` | Nomes das colunas, se forem diferentes do padrão |
