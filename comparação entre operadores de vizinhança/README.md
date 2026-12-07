# CVRP com Two-Commodity Flow: benchmark FULL, CLQ, CAD e ROT

> **Estado do projeto:** especificação técnica e protocolo experimental. Este README documenta o comportamento **planejado** para a implementação em Python; não constitui uma declaração de que os módulos, os testes ou os resultados experimentais já estejam disponíveis.

Este projeto investiga o **Problema de Roteamento de Veículos Capacitados (Capacitated Vehicle Routing Problem — CVRP)** por meio da formulação matemática **Two-Commodity Flow simétrica (F3/2CF)**, resolvida com o **Gurobi 14**, e compara quatro abordagens sob o mesmo orçamento computacional:

| Abordagem | Estratégia |
|---|---|
| **FULL** | Resolver a formulação F3 sobre o conjunto completo de arestas admissíveis. |
| **CLQ — Clique** | Resolver repetidamente a F3 restrita a subgrafos definidos por clientes livres selecionados individualmente, favorecendo proximidade. |
| **CAD — Cadeia** | Resolver repetidamente a F3 restrita a subgrafos definidos por trechos consecutivos de rotas. |
| **ROT — Rotas** | Resolver repetidamente a F3 restrita a subgrafos definidos por rotas inteiras próximas da rota que contém a semente. |

Nas três matheurísticas, cada iteração resolve **um subproblema F3** e utiliza busca local para refinar as soluções encontradas. O método FULL, por outro lado, resolve diretamente a formulação sobre o grafo completo. Um solver exato aplicado a subproblemas **não torna a matheurística globalmente exata**: os limites e as provas de otimalidade desses subproblemas não certificam o ótimo do CVRP original.

## Sumário

- [Objetivo científico](#objetivo-científico)
- [Escopo e dados de entrada](#escopo-e-dados-de-entrada)
- [Formulação Two-Commodity Flow](#formulação-two-commodity-flow)
- [Funcionamento das matheurísticas](#funcionamento-das-matheurísticas)
- [Configurações do experimento](#configurações-do-experimento)
- [Orçamentos de tempo](#orçamentos-de-tempo)
- [Organização do repositório](#organização-do-repositório)
- [Arquivos de resultados e retomada](#arquivos-de-resultados-e-retomada)
- [Execução no Windows](#execução-no-windows)
- [Validação e análise](#validação-e-análise)
- [Plano de implementação](#plano-de-implementação)
- [Limitações e referências](#limitações-e-referências)

## Objetivo científico

No CVRP clássico, cada cliente deve ser atendido **exatamente uma vez** por uma das **K rotas**, com demanda total de cada veículo limitada à capacidade **Q**. Todas as rotas partem de um depósito físico e retornam a ele, minimizando o custo total de deslocamento. As instâncias estudadas utilizam **custos simétricos**: `c[i,j] = c[j,i]`.

A pergunta central é: **sob o mesmo orçamento de 3.600 segundos por execução, é mais vantajoso resolver a F3 integralmente ou aplicá-la repetidamente a subgrafos construídos pelos operadores CLQ, CAD e ROT?**

As comparações consideram a qualidade final da solução, o tempo para atingir o melhor custo conhecido (*Best Known Solution*, BKS), a evolução do custo ao longo do tempo, a taxa de obtenção de soluções factíveis, o esforço de construção/otimização dos modelos e a variabilidade entre sementes experimentais.

Em experimentos preliminares relatados pelo autor, a F3 apresentou desempenho favorável frente às implementações testadas de MTZ, Single-Commodity Flow (SCF) e cortes de capacidade para instâncias com aproximadamente até 60 clientes. Essa observação é contextual e **não demonstra superioridade universal da F3**.

## Escopo e dados de entrada

### Instâncias VRPLIB

Os dados de cada instância são obtidos de arquivos **`.vrp`** e suas respectivas soluções de referência **`.sol`**. A implementação deverá:

1. Ler a capacidade dos veículos (`Q`), as demandas, as coordenadas ou a matriz de custos e a regra de distância definida no `.vrp`.
2. Obter o número fixo de veículos **`K`** a partir da informação disponibilizada na instância, do seu identificador ou da solução `.sol`, conforme o formato disponível; verificar a consistência com o número de rotas não vazias da solução de referência.
3. Obter e conferir o **BKS**, incluindo a recomputação do custo da solução `.sol` com a mesma regra de distância adotada no experimento.
4. Registrar a origem dos arquivos, os hashes de integridade, a regra de arredondamento, o valor de K e se o BKS tem prova conhecida de otimalidade.
5. **Sinalizar inconsistências** de dados; não deduzir automaticamente `K = ceil(demanda_total/Q)` nem tratar um BKS conhecido como ótimo provado sem evidência.

O mesmo **K fixo** e a mesma matriz de custos devem ser utilizados nas quatro abordagens. A formulação principal assume **demandas de clientes estritamente positivas**; instâncias que não satisfizerem essa hipótese exigem avaliação adicional da formulação e do tratamento de ciclos.

## Formulação Two-Commodity Flow

### Notação

A formulação usa uma cópia artificial do depósito. O nó **0** é o depósito original e **t** é sua cópia; ambos representam **o mesmo local físico**. A duplicação serve à representação matemática dos fluxos, não à criação de um segundo depósito real.

| Símbolo | Significado |
|---|---|
| `N = {1,…,n}` | Conjunto de clientes. |
| `0`, `t = n+1` | Depósito original e cópia do depósito. |
| `V = N ∪ {0,t}` | Vértices da formulação. |
| `E` | Arestas não direcionadas entre clientes e de cada depósito representado aos clientes; não inclui `{0,t}`. |
| `A` | Duas orientações auxiliares de cada aresta de `E`, para os fluxos. |
| `δ(i)` | Vizinhos permitidos do vértice `i`. |
| `q_i > 0` | Demanda do cliente `i`. |
| `D = Σ q_i` | Demanda total. |
| `Q`, `K` | Capacidade por veículo e número **exato** de rotas. |
| `c_ij = c_ji` | Custo simétrico da ligação; `c_it = c_0i`. |
| `x_ij ∈ {0,1}` | Variável binária **única por aresta não direcionada**: seleção da ligação `{i,j}`. |
| `f_ij ≥ 0`, `f_ji ≥ 0` | Fluxos contínuos em sentidos opostos da ligação `{i,j}`. |
| `E' ⊆ E` | Conjunto de arestas permitido em um subproblema; FULL utiliza `E`. |
| `C` | Clientes livres selecionados pela vizinhança. |
| `S` | Soluções guardadas para a construção da vizinhança. |
| `s*` | Melhor solução factível conhecida até a iteração. |
| `κ` | Tamanho adaptativo da vizinhança: clientes em CLQ/CAD ou rotas em ROT. |

Para a formulação completa:

\[
E=\bigl\{\{i,j\}:i,j\in N,\ i<j\bigr\}
\cup\bigl\{\{0,i\}:i\in N\bigr\}
\cup\bigl\{\{i,t\}:i\in N\bigr\}.
\]

A ligação `{0,t}` **não existe**. Na implementação, cada aresta física entre clientes resulta em **uma binária** e **duas variáveis de fluxo**, não duas binárias independentes por sentido.

### Função objetivo e restrições

A seguir, `x_ij` denota a variável binária da aresta não direcionada `{i,j}`. As equações abaixo reproduzem a **formulação de trabalho descrita no protocolo**; constituem uma apresentação didática da família two-commodity flow, não uma transcrição literal do artigo de referência.

**Objetivo — minimizar o custo total:**

\[
\min\sum_{\{i,j\}\in E}c_{ij}x_{ij}.
\]

**R1 — grau de cada cliente:**

\[
\sum_{j\in\delta(i)}x_{ij}=2,\quad\forall i\in N.
\]

**R2 e R3 — grau dos dois nós que representam o depósito:**

\[
\sum_{i\in N}x_{0i}=K,\qquad\sum_{i\in N}x_{it}=K.
\]

**R4 — balanço de fluxo em cada cliente:**

\[
\sum_{j\in\delta(i)}(f_{ji}-f_{ij})=2q_i,\quad\forall i\in N.
\]

**R5 e R6 — totais de fluxo nos depósitos:**

\[
\sum_{i\in N}f_{0i}=D,\qquad
\sum_{i\in N}f_{ti}=KQ.
\]

**R7 — acoplamento entre fluxo e seleção de aresta:**

\[
f_{ij}+f_{ji}=Qx_{ij},\quad\forall\{i,j\}\in E.
\]

**R8 e R9 — domínios das variáveis:**

\[
x_{ij}\in\{0,1\},\quad\forall\{i,j\}\in E;
\qquad f_{ij}\geq0,\quad\forall(i,j)\in A.
\]

A restrição R6 é redundante em presença das demais equações indicadas no protocolo, mas poderá ser mantida para conferência da implementação. A eliminação de subciclos desconectados depende da hipótese de **demandas estritamente positivas**. O decodificador deve identificar os dois depósitos como um único depósito físico e verificar as rotas reconstruídas — sem pressupor que toda componente do modelo seja literalmente um caminho `0 → t`.

### Quebra de simetria de orientação das rotas

Sem restrições adicionais, cada rota com dois ou mais clientes pode ser escrita como `0 → a … b → t` ou `0 → b … a → t`; uma solução com K rotas tem até `2^K` representações na F3, e o pool do Gurobi se enche de cópias da mesma solução física. A implementação adiciona (configurável em `f3.symmetry_breaking = "orientation" | "none"`) uma variável contínua `p_i ∈ [1, n]` por cliente, igual ao índice do extremo da rota ligado ao nó `0`:

\[
\begin{aligned}
&\text{S1:}\quad 1+(i-1)\,x_{0i}\le p_i\le n-(n-i)\,x_{0i}, && \forall i\in N;\\
&\text{S2:}\quad |p_i-p_j|\le (n-1)(1-x_{ij}), && \forall \{i,j\}\in E,\ i,j\in N;\\
&\text{S3:}\quad p_i\le n-(n-i)\,x_{it}, && \forall i\in N.
\end{aligned}
\]

Assim, o extremo ligado a `0` tem índice menor ou igual ao extremo ligado a `t`, e cada solução física passa a ter **uma única** representação (rotas de um cliente usam `{0,i}` e `{i,t}` com `p_i = i`; caminhos degenerados `0…0`/`t…t` deixam de ser admissíveis). Nenhuma solução física é excluída, de modo que o ótimo e a representabilidade de `s*` em `E'` não mudam. As restrições S1–S3 **não fazem parte da formulação de Baldacci et al. (2004)**: são uma adição metodológica. Por padrão elas valem também em FULL (`f3.symmetry_breaking_in_full = true`), para manter uma única implementação da F3; esse efeito sobre FULL deve ser avaliado no piloto. A coluna `pool_physical_duplicates` de `iterations.csv` registra quantas soluções do pool repetiram uma solução física já vista (o Gurobi ocasionalmente guarda a mesma solução duas vezes; a deduplicação continua ativa).

**Modelo completo e submodelos:** utilizar uma **única implementação da F3**. FULL recebe `E' = E`; CLQ, CAD e ROT recebem seus respectivos subconjuntos `E'`. Em todos os casos, **todos os clientes, a capacidade Q e o número fixo K permanecem no modelo**. A vizinhança restringe as **arestas permitidas**, não os clientes atendidos.

## Funcionamento das matheurísticas

As abordagens CLQ, CAD e ROT seguem a mesma estrutura, diferindo apenas na escolha de `C` e, portanto, no subgrafo permitido.

### 1. Construir uma solução inicial: Fisher–Jaikumar

A implementação aprovada é uma variante **multi-start** voltada a produzir boas soluções iniciais sem consumir todo o orçamento:

1. Gerar **até oito** configurações reprodutíveis e diversificadas de sementes de rota; com coordenadas, combinar varredura angular e diversidade espacial; apenas com matriz de custos, usar representantes diversificados por distância.
2. Para cada configuração, resolver a **atribuição generalizada capacitada (GAP)**, com até **10 segundos de otimização por tentativa**. As sementes ficam reservadas às próprias rotas, e as demandas das demais atribuições respeitam a capacidade residual. A montagem do GAP também consome o orçamento da inicialização.
3. Construir cada rota usando **inserção de menor custo incremental** e aplicar 2-opt/Or-opt.
4. Selecionar a melhor solução factível construída e refiná-la com a busca local completa.
5. Limitar **toda a inicialização**, incluindo geração de sementes, GAPs, montagem de modelos, construção de rotas e refinamento, a **180 segundos**.

Como custo aproximado de atribuição ao grupo ancorado em `s_k`, utilizar a proposta:

\[
a_{ik}=c_{0i}+c_{i,s_k}-c_{0,s_k}.
\]

A atribuição deve respeitar `Σ_k y_ik = 1` para cada cliente não semente e `Σ_i q_i y_ik ≤ Q - q_(s_k)` em cada rota, com `y_ik` binário. Caso uma tentativa não produza atribuição factível, tentar outra configuração ou reparo capacitado validado — **nunca utilizar uma atribuição inviável**.

Para uma mesma instância e semente experimental, os três métodos devem começar com **a mesma solução inicial refinada**, aplicando o mesmo procedimento. Sua construção é executada e cronometrada dentro do orçamento de **cada método**, sem aproveitamento gratuito de resultados prévios.

### 2. Aplicar busca local: first improvement

Adotar **first improvement**: aceitar o primeiro movimento que melhore estritamente o custo e mantenha a solução factível, reiniciando a sequência de busca após cada melhoria.

Ordem de operadores:

1. **2-opt** intrarrota;
2. **Or-opt** intrarrota;
3. **Inserção** de cliente entre rotas;
4. **Troca** de clientes entre rotas;
5. **2-opt\*** entre rotas.

Verificar incrementalmente demanda, custo e manutenção de **K rotas não vazias**. A ordem de varredura dos movimentos e os desempates precisam ser reprodutíveis.

### 3. Inicializar a busca

- `s*`: melhor solução após o refinamento inicial;
- `S = {s*}`: conjunto inicial de soluções guardadas;
- `κ = 3` clientes para **CLQ** e **CAD**;
- `κ = 2` rotas para **ROT**;
- cada execução usa **um único** operador do começo ao fim.

Uma semente de vizinhança é escolhida aleatoriamente entre clientes **sem reposição**. Depois que todos forem utilizados, o conjunto de sementes elegíveis é renovado.

### 4. Selecionar clientes livres

| Operador | Seleção de `C` | Limites de `κ` |
|---|---|---|
| **CLQ** | Incluir a semente e sortear os demais clientes individualmente, privilegiando os próximos. | 3–60 clientes, limitado por `n`. |
| **CAD** | Iniciar com trecho consecutivo contendo a semente e completar com trechos de outras rotas próximas. | 3–60 clientes, limitado por `n`. |
| **ROT** | Selecionar a rota inteira da semente e as rotas inteiras mais próximas dela. | 2–12 rotas, limitado por `K`. |

**CLQ — sorteio ponderado.** Dada uma semente `s`, o peso do cliente elegível `i` é:

\[
w_i=\exp\left(-\frac{c_{si}}{\tau}\right),\qquad
P(i)=\frac{w_i}{\sum_{j\in U}w_j},
\]

em que `U` são os candidatos ainda elegíveis e `τ` é a **mediana das distâncias estritamente positivas** até eles. O sorteio é sem reposição; em caso degenerado sem distâncias positivas, adotar sorteio uniforme.

**CAD — trechos consecutivos.** Selecionar primeiro um trecho contendo a semente com até `ceil(κ/2)` clientes da sua rota. Completar `κ` com trechos consecutivos de **outras rotas**, começando em clientes próximos da semente e expandindo por adjacência. Não duplicar clientes. A definição prevista para CAD não se aplica diretamente a `K = 1`; esses casos devem ser sinalizados.

**ROT — proximidade entre rotas.** Com `A` igual à rota que contém a semente e `B` igual a uma rota candidata:

\[
d(A,B)=\frac{1}{|A|}\sum_{i\in A}\min_{j\in B}c_{ij}.
\]

Selecionar as rotas com menor `d(A,B)`. Em caso de empate, realizar sorteio **uniforme e reprodutível**. Essa função pode satisfazer `d(A,B) ≠ d(B,A)` porque calcula médias sobre conjuntos diferentes; **as arestas do CVRP permanecem não direcionadas e seus custos continuam simétricos**.

### 5. Construir o subgrafo permitido

Para **cada solução armazenada em S**, determinar a *fronteira* de `C`: clientes imediatamente anteriores e posteriores aos livres nas rotas, desde que não pertençam a `C`. O depósito físico também pode integrar a fronteira.

O conjunto de arestas físicas permitidas é a união de:

1. Todas as arestas de todas as soluções em `S`;
2. Todas as arestas entre **pares de clientes livres**;
3. Arestas entre clientes livres e vértices da fronteira;
4. Arestas entre vértices da fronteira;
5. Arestas entre clientes livres e o depósito.

**Não** adicionar indiscriminadamente todas as arestas incidentes aos clientes livres.

Para obter `E'` no grafo matemático, cada aresta física entre clientes é preservada. Já uma ligação física permitida **depósito–cliente `i`** é representada por **duas** arestas alternativas `{0,i}` e `{i,t}`, ambas com o mesmo custo. **Não** criar `{0,t}`. Essa duplicação representa um único depósito físico, e deve ser verificado por testes que as soluções de `S` — ao menos `s*` — continuem representáveis no submodelo.

### 6. Resolver uma F3 restrita e refinar resultados

Cada iteração monta **um modelo F3 restrito** e faz **uma chamada ao Gurobi**, com até **30 segundos de otimização** (ou menos, conforme o tempo global e o tempo já consumido na mesma tentativa lógica após retomada).

**Não fornecer warm start:** as soluções em `S` contribuem apenas com arestas disponíveis no subgrafo; não preencher o atributo `Start` com seus valores.

Configuração inicial do pool de soluções em cada subproblema:

- `PoolSearchMode = 1`;
- `PoolSolutions = 20`;
- selecionar até **cinco soluções físicas distintas de menor custo entre as disponíveis** após a otimização, utilizando `SolCount`, `SolutionNumber` e `Xn` conforme a API;
- reconstruir e normalizar cada solução, removendo duplicatas provenientes de inversão das rotas, troca de ordem das rotas ou representações equivalentes dos depósitos;
- aplicar a busca local em **rotas completas**, inclusive admitindo arestas fora do subgrafo recém-resolvido, e deduplicar novamente.

O pool **não exige cinco ou vinte otimizações separadas**, nem garante que as cinco melhores soluções matematicamente possíveis tenham sido encontradas. A configuração é uma **base para o piloto**, a ser avaliada em relação ao custo computacional.

Seja `L` o conjunto das soluções refinadas distintas. Se uma delas melhorar `s*`, atualizar a melhor solução. Quando `L` não estiver vazio, fazer `S = {s*} ∪ L`, com no máximo **seis** soluções distintas. Se não houver solução retornada pelo solver, conservar o `S` anterior. O custo de `s*` **nunca pode piorar**.

### 7. Adaptar κ

A adaptação usa **o gap do subproblema**, não a melhoria da solução global:

| Resultado do subproblema | Atualização |
|---|---|
| Solução encontrada e `MIPGap ≤ 0,01` (1%) | `κ ← min(κ + 1, κ_max)` |
| Solução encontrada e gap maior que 1% | `κ ← max(κ - 1, κ_min)` |
| Nenhuma solução encontrada | `κ ← max(κ - 1, κ_min)` |

Os limites são ajustados ao número real de clientes ou rotas. Um gap de subproblema **não é uma prova de otimalidade global do CVRP**.

### 8. Encerrar

**O BKS não é critério de parada.** As matheurísticas **continuam buscando melhorias mesmo quando `c(s*) ≤ BKS`**, inclusive se encontrarem uma solução com custo menor que o BKS registrado. O encerramento normal ocorre quando o orçamento global de **3.600 segundos ativos** é esgotado. Interrupções por falha, inviabilidade comprovada ou cancelamento devem ser registradas separadamente como encerramentos excepcionais.

O BKS permanece como **referência de qualidade** para calcular desvios, registrar o primeiro instante em que foi alcançado e identificar eventuais melhorias sobre a referência, mas **nunca deve acionar uma condição de parada**. No método FULL, o solver também pode encerrar normalmente caso prove a otimalidade do modelo completo antes do limite de tempo; isso não é o mesmo que interromper a busca por alcançar o BKS.

## Configurações do experimento

| Item | Protocolo aprovado ou configuração inicial |
|---|---|
| Métodos | FULL, CLQ, CAD e ROT. |
| Sementes experimentais | **1, 2, 3, 4, 5** para os quatro métodos. |
| Repetições extras | Não previstas por padrão: uma execução por instância, método e semente. |
| Gurobi | **Versão 14**; registrar subversão e informações da licença instaladas. |
| Sistema operacional | **Windows 10**. |
| Hardware informado | Notebook **Lenovo com Intel Core i7**; registrar modelo exato da CPU e RAM quando disponíveis. |
| Paralelismo do Python | **Não utilizar**; executar uma combinação por vez. |
| `Threads` | **0** (configuração automática de threads **internos do Gurobi**). Isso não implica execução em um único núcleo. |
| `Cuts` | **-1**, comportamento automático do Gurobi. |
| `Presolve` | **-1**, comportamento automático do Gurobi. |
| Quebra de simetria | `f3.symmetry_breaking = "orientation"` (S1–S3), aplicada aos subproblemas e, por padrão, a FULL. |
| Pool da F3 restrita | `PoolSearchMode=1`, `PoolSolutions=20`; até cinco soluções físicas distintas aproveitadas. |
| Warm start | **Nenhum** nos subproblemas F3; protocolo-base de FULL também sem solução inicial externa. |
| Ordem das execuções | Sequencial, balanceada ou sorteada de forma reprodutível para reduzir efeitos da carga/temperatura da máquina. |

**Cortes (*cuts*)** são desigualdades válidas que o Gurobi pode gerar para fortalecer a relaxação linear. O protocolo propõe manter seus parâmetros automáticos; **não** implementar cortes adicionais próprios sem nova decisão metodológica. Registrar, também, `Seed`, `MIPGap`, `TimeLimit` e outros parâmetros relevantes do Gurobi.

## Orçamentos de tempo

O cronômetro é de **tempo de parede ativo**, incluindo **montagem de modelos** e demais etapas computacionais da abordagem. A função `model.optimize()` é um método da API do **Gurobi**, responsável por iniciar a otimização de um modelo já construído — **não é uma restrição nem parte matemática da formulação Two-Commodity Flow**.

| Orçamento | Limite | O que contabiliza |
|---|---:|---|
| **Global** | **3.600 s** por execução | Leitura e preparação considerada parte da execução, criação de variáveis/restrições, inicialização (quando aplicável), construção de subgrafos, chamadas ao solver, busca local, extração, validação e persistência. |
| **Fisher–Jaikumar** | **180 s** dentro dos 3.600 s | Multi-start, modelos GAP e sua montagem, otimização GAP, construção de rotas e refinamento inicial. |
| **GAP** | **10 s de otimização** por tentativa | Tempo do solver para uma atribuição capacitada; a montagem fica contabilizada em FJ e global. |
| **F3 restrita** | **30 s de otimização** por subproblema | Tempo de solver de uma mesma iteração lógica, acumulado mesmo que essa iteração seja retomada após uma interrupção. A montagem conta no tempo global. |

**Regras obrigatórias:**

- Iniciar o relógio global **antes da primeira operação computacional incluída na execução**; aplicar exatamente a mesma regra de preparação a todos os métodos. FULL não executa Fisher–Jaikumar; CLQ/CAD/ROT iniciam sua contagem antes dessa inicialização.
- Usar `time.perf_counter()` para medição dos trechos ativos.
- Para FULL, **montar a F3 primeiro** e só então ajustar `TimeLimit` ao tempo global restante.
- Para CLQ/CAD/ROT, **montar o submodelo primeiro** e usar `TimeLimit = min(30 - tempo_de_otimização_já_consumido_no_subproblema, tempo_global_restante)`.
- Para um GAP, utilizar no máximo `min(10 - otimização_já_consumida_no_GAP, 180 - tempo_FJ_decorrido, tempo_global_restante)`.
- Não iniciar `optimize()` se qualquer limite pertinente estiver esgotado.
- A interrupção ou retomada **não renova** nenhum dos orçamentos. O período em que o programa esteve desligado não conta.

A chamada ao Gurobi pode ultrapassar ligeiramente o limite nominal em certas condições de processamento interno; o benchmark deve registrar o **tempo efetivo de parede**, e não presumir que todo `TimeLimit` seja obedecido ao milissegundo.

## Organização do repositório

Estrutura **planejada** (módulos ainda sujeitos à implementação e testes):

```text
benchmark/
├── README.md
├── data/
│   └── instances/                # .vrp e .sol originais, sem modificações
├── configs/
│   └── experiment.json           # parâmetros congelados por experimento
├── src/
│   ├── instance_io.py            # leitura e validação das instâncias
│   ├── f3_model.py               # construtor compartilhado da formulação F3
│   ├── decode_validate.py        # reconstrução e validação de rotas
│   ├── fisher_jaikumar.py        # inicialização multi-start + GAP
│   ├── local_search.py           # 2-opt, Or-opt, inserção, troca, 2-opt*
│   ├── neighborhoods.py          # CLQ, CAD, ROT, fronteiras e E'
│   ├── solver.py                 # interface Gurobi, pool e callbacks
│   ├── persistence.py            # CSVs, checkpoints e recuperação
│   ├── runner.py                 # controle de orçamento e experimentos
│   └── analysis.py               # consolidação e análise dos resultados
└── results/
    └── <run_id>/
        ├── progress.csv          # eventos cronológicos e batimentos
        ├── iterations.csv        # iterações concluídas (CLQ/CAD/ROT)
        ├── results.csv           # resultado final da execução
        └── checkpoint.json       # estado durável para retomada
```

Não criar `events.csv`, `summary.csv`, `aggregate_runs.csv`, `heartbeat.json` ou `best_solution.json` como requisitos adicionais; as informações correspondentes foram distribuídas entre os **quatro arquivos acima**. A melhor solução precisa ser preservada no checkpoint e registrada em formato reconstruível no resultado final.

**Dependências:** Python 3.9+, `gurobipy` compatível com **Gurobi 14** (com licença configurada) e NumPy (gerador pseudoaleatório `PCG64`, cujo estado é salvo no checkpoint). Além dos arquivos listados, há `requirements.txt`, a pasta `tests/` (pytest) e, em cada `results/<run_id>/`, um arquivo operacional `.writer.lock` que impede dois processos de escreverem no mesmo diretório.

### Instalação e uso

```bash
pip install -r requirements.txt
```

Coloque os pares `.vrp`/`.sol` em `data/instances/` e, a partir da pasta `benchmark`:

```bash
python src/runner.py --config configs/experiment.json --validate-only
```

```bash
python src/runner.py --config configs/experiment.json
```

```bash
python src/runner.py --config configs/experiment.json --instances A-n32-k5 --methods CLQ ROT --seeds 1 --global-budget 120
```

```bash
python src/analysis.py --results-dir results
```

```bash
python -m pytest -q tests
```

Reexecutar o mesmo comando retoma execuções interrompidas e pula as concluídas. `--global-budget` serve para pilotos: altera o `config_hash` e, portanto, gera `run_id` distintos dos definitivos. `--list` mostra a ordem planejada das execuções sem executá-las.

## Arquivos de resultados e retomada

Para cada combinação instância–método–semente–configuração, gerar um `run_id` estável a partir de identificadores e hashes, de forma que a retomada utilize os mesmos arquivos. Utilizar **um único escritor** em cada diretório e não executar benchmarks em paralelo por Python.

### `progress.csv`

Histórico temporal, atualizado **durante** a execução. Deve registrar, conforme aplicável:

- início da execução ou da inicialização (`INIT`);
- novas melhores soluções (`INCUMBENT_FOUND`);
- iterações confirmadas (`ITERATION_COMMITTED`);
- primeira chegada ao BKS (`TARGET_REACHED`), **somente como evento de monitoramento, sem encerrar a execução**;
- batimentos periódicos (`HEARTBEAT`), inclusive durante otimizações longas;
- interrupção, retomada, falha, timeout ou encerramento.

Campos sugeridos: `event_id`, `run_id`, `event_type`, `method`, `iteration`, `elapsed_global_s`, `elapsed_fj_s`, `elapsed_current_optimize_s`, `best_cost`, `candidate_cost`, `best_bound`, `mip_gap`, `solver_status`, `kappa`, `message`.

### `iterations.csv`

**Uma linha por iteração confirmada** de CLQ, CAD ou ROT. Não é necessário fabricar iterações para FULL.

Campos sugeridos:

| Grupo | Colunas principais |
|---|---|
| Identificação | `run_id`, `instance_id`, `method`, `seed`, `iteration`. |
| Relógio | `elapsed_start_s`, `elapsed_end_s`. |
| Vizinhança | `kappa_before`, `kappa_after`, `seed_customer`, `free_customer_count`, `selected_route_count`. |
| Dimensão da F3 | `allowed_edge_count`, `binary_var_count`, `flow_var_count`. |
| Tempo por etapa | `subgraph_build_s`, `model_build_s`, `optimize_s`, `postprocess_s`, `local_search_s`, `persistence_s`. |
| Otimização local | `solver_status`, `sol_count`, `subproblem_obj`, `subproblem_bound`, `subproblem_mip_gap`. |
| Evolução da solução | `best_cost_before`, `best_cost_after`, `improved`, `gap_bks_pct`, `reached_bks`. |
| Aproveitamento | `pool_distinct_count`, `refined_distinct_count`. |
| Retomada | `checkpoint_version`, `resumed`, `restart_count`. |

### `results.csv`

**Uma linha final por `run_id`**, contendo método, instância, semente, status, solução factível encontrada, custo validado, rotas serializadas em JSON numa célula, BKS, desvio percentual relativo ao BKS, tempo até BKS, tempo total, tempo acumulado de montagem, tempo de solver, iterações, subproblemas, reinícios e motivo de parada.

**Somente FULL** pode registrar o limite dual e o **MIP gap global** da F3 completa. Não preencher esses campos nas matheurísticas com o gap do seu último subproblema.

O **desvio percentual ao BKS** é:

\[
\operatorname{gap}_{BKS}(\%)=100\,\frac{c(s^*)-BKS}{BKS},\qquad BKS>0.
\]

Valores negativos são possíveis quando o custo de referência é superado. Esse indicador **não** é o `MIPGap` do Gurobi.

### `checkpoint.json`

Persistir, de maneira **atômica**, o estado suficiente para continuar o algoritmo externo:

- versão do formato, `run_id` e hashes de instância/configuração;
- método, semente experimental, etapa e iteração atual;
- melhor solução `s*` (rotas e custo) e conjunto `S` (até seis soluções);
- `κ`, clientes sementes ainda não utilizados e estados RNG (Python/NumPy);
- contadores acumulados global (**3.600 s**), inicialização (**180 s**), otimização F3 atual (**30 s**) e GAP atual (**10 s**);
- solução/evento/linha de iteração mais recente confirmados;
- reinícios e estado final/em andamento.

**Protocolo de escrita:** validar a iteração → gravar `checkpoint.json` em arquivo temporário, sincronizar e renomear atomicamente → acrescentar de modo idempotente os registros confirmados a `iterations.csv` e `progress.csv`. Na retomada, reconciliar o checkpoint com os CSVs, reconstruir linhas faltantes e remover apenas a cauda CSV incompleta. `results.csv` também deve ser idempotente por `run_id`.

**Limitação importante:** o Gurobi não restaura automaticamente sua árvore interna de *branch-and-bound* após a interrupção do processo Python. A retomada restaura o **estado do algoritmo externo**, reconstrói o modelo quando necessário e fornece **somente o tempo restante** ao solver; não se deve afirmar continuidade exata da busca interna. Execuções retomadas serão identificadas e analisadas separadamente das execuções contínuas.

O tempo ativo efetivamente gasto depois do último registro durável pode não ser recuperável com precisão perfeita após um desligamento abrupto. Registrar essa incerteza e empregar contabilização conservadora, sem afirmar que o relógio foi recuperado de forma exata. O tempo em que a máquina permaneceu desligada **não** integra o orçamento ativo.

## Execução no Windows

O ambiente previsto é **Windows 10**. Para reduzir o risco de suspensão automática do computador durante um benchmark longo, o programa principal **deve conter o trecho abaixo**, conforme especificado pelo autor. A função `executar_benchmark()` deverá estar implementada/importada antes da execução desse bloco.

```python
import ctypes

ES_CONTINUOUS       = 0x80000000  # o pedido vale até ser desfeito
ES_SYSTEM_REQUIRED  = 0x00000001  # não suspender nem hibernar por inatividade
ES_DISPLAY_REQUIRED = 0x00000002  # manter a tela ligada

if ctypes.windll.kernel32.SetThreadExecutionState(
        ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) == 0:
    print("AVISO: o Windows recusou o pedido para não suspender.")

try:
    tabela_resultados = executar_benchmark()
finally:
    # Devolve o comportamento normal de energia, mesmo se der erro ou você interromper.
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
```

A chamada solicita ao Windows que evite suspensão por inatividade e mantenha a tela ligada até que o estado normal de energia seja restaurado. **Não garante** impedir suspensão manual, desligamentos ou restrições impostas por políticas externas. Essa proteção é operacional; **não altera a formulação F3 nem estende os 3.600 segundos**. Em sistemas não Windows, a API `ctypes.windll` exige tratamento específico por plataforma.

## Validação e análise

### Testes necessários antes do benchmark definitivo

- Verificar o custo de soluções `.sol` usando a regra de distância dos respectivos `.vrp`.
- Conferir a interpretação de `K`, dos dois depósitos e das variáveis binárias/contínuas.
- Resolver instâncias muito pequenas, comparando F3 com enumeração ou outra formulação validada.
- Testar uma rota com um único cliente (`0–i–t`, custo `2*c_0i`).
- Testar balanços de fluxo e capacidade em exemplos controlados.
- Rejeitar demandas individuais maiores que `Q` e soluções com clientes ausentes/duplicados.
- Assegurar que `s*` continue representável no subgrafo permitido.
- Testar `κ` mínimo/máximo, sorteio sem reposição, desempates e deduplicação de rotas equivalentes.
- Garantir que nenhuma busca local altere indevidamente o número de rotas ou exceda a capacidade.
- Simular interrupções antes/depois de checkpoints, durante gravação CSV e no meio da otimização.
- Verificar que a retomada não duplica registros nem **reinicia** os contadores de tempo.
- Verificar que atingir ou superar em qualidade o BKS **não interrompe** CLQ, CAD ou ROT e que os eventos `TARGET_REACHED` são apenas informativos.
- Medir o custo adicional do pool de soluções e validar a inicialização Fisher–Jaikumar em instâncias-piloto representativas.

### Métricas e cuidados de interpretação

**Métricas principais:** desvio percentual ao BKS, tempo ativo até o BKS e proporção de instâncias em que o BKS foi atingido. Quando o alvo não for alcançado, o tempo até BKS deve ser tratado como observação **censurada**.

**Métricas complementares:** evolução do custo ao longo do tempo, custo inicial, melhorias absolutas/relativas, tempo até primeira solução factível, distribuição de `κ`, tamanhos dos subgrafos, tempos de modelagem/solver/busca local e dispersão entre as cinco sementes.

As quatro abordagens devem ser comparadas pelo **mesmo custo objetivo** e pelo **mesmo orçamento global**, evitando comparar diretamente o gap local de um subproblema matheurístico com o MIP gap global de FULL. **Nenhuma matheurística deve interromper a busca por atingir ou superar em qualidade o BKS**: o custo final é o melhor encontrado dentro dos 3.600 segundos ativos. Para FULL, registrar separadamente eventual término antecipado por prova de otimalidade ou outra condição própria do solver. O instante de chegada ao BKS é uma métrica de desempenho, não uma condição de encerramento.

## Plano de implementação

Ordem recomendada para tornar o protocolo executável e auditável:

1. Validar leitor `.vrp`/`.sol`, custos, BKS, K e hashes dos arquivos.
2. Implementar o validador independente de rotas e a função compartilhada de construção F3.
3. Implementar e testar o decodificador do modelo com depósito duplicado.
4. Implementar Fisher–Jaikumar multi-start/GAP e a busca local `first improvement`.
5. Implementar CLQ, CAD e ROT, a construção das fronteiras e `E'`.
6. Implementar o acesso ao pool do Gurobi, a deduplicação e o conjunto `S`.
7. Implementar cronômetros de montagem/otimização e os quatro orçamentos hierárquicos.
8. Implementar gravação progressiva, checkpoint atômico, reconciliação e recuperação.
9. Executar pilotos, incluindo interrupções artificiais e instâncias com diferentes portes.
10. Congelar parâmetros, executar as cinco sementes por método e analisar os quatro resultados.

## Limitações e referências

**Limitações do protocolo:** a F3 é uma formulação exata, mas os três métodos que restringem arestas são matheurísticos; o pool é limitado por tempo; uma execução reiniciada não recupera a árvore interna do solver; e a evidência de qualidade do BKS depende de cada instância. As escolhas de parâmetros do pool e o desempenho da variante multi-start precisam de **validação piloto**. Este README documenta um **projeto a implementar e verificar**, não resultados experimentais já realizados.

### Referências

1. Baldacci, R.; Hadjiconstantinou, E.; Mingozzi, A. (2004). *An Exact Algorithm for the Capacitated Vehicle Routing Problem Based on a Two-Commodity Network Flow Formulation*. **Operations Research**, 52(5), 723–738. A formulação aqui apresentada é uma reconstrução didática e deve ser confrontada com a publicação original.
2. Fisher, M. L.; Jaikumar, R. (1981). *A Generalized Assignment Heuristic for Vehicle Routing*. **Networks**, 11(2), 109–124.
3. **Gurobi Optimizer Reference Manual**, especialmente API Python, parâmetros `TimeLimit`, `Threads`, `Seed`, `Cuts`, `Presolve`, `PoolSearchMode`, `PoolSolutions` e atributos `SolCount`, `SolutionNumber`, `Xn`, `ObjVal`, `ObjBound`, `MIPGap`.
4. **Fonte de especificação interna:** `cvrp_usando_operadores_vizinhanca.md`; regras operacionais complementadas pelas decisões metodológicas aprovadas para o benchmark.

---

**Observação sobre reprodução:** antes de publicar resultados, registrar a versão exata do Gurobi 14, a versão do Python, a licença, o modelo completo do Intel Core i7, a memória RAM, o identificador de commit e os hashes de dados/configurações. Todas as mudanças metodológicas após o piloto devem ser documentadas e congeladas antes das execuções definitivas.
