# CVRP Benchmark · Dashboard visual

Dashboard de resultados do CVRP usando **HTML, CSS e JavaScript separados**, sem pacotes externos e sem servidor Python personalizado. Lê automaticamente os dados de `resultados_f3_reinicio/real/`, diretamente na raiz do projeto.

## Estrutura

```text
benchmark/
├── dashboard/
│   ├── index.html
│   ├── style.css
│   ├── script.js
│   ├── reader.js
│   └── README.md
├── resultados_f3_reinicio/
│   └── real/
│       └── <identificador-da-execucao>/
│           ├── results.csv
│           ├── progress.csv
│           ├── iterations.csv
│           └── checkpoint.json
└── benchmark_CVRP_F3_FULL_CLQ_CAD_ROT.ipynb
```

## Abrir

No terminal do VS Code, **na raiz `benchmark/`**, executar:

```powershell
python -m http.server 8000 --bind 127.0.0.1
```

Abrir `http://localhost:8000/dashboard/`. Não abrir com `file://` e não iniciar o servidor dentro de `dashboard/`.

## O que mostra

- **Resumo:** KPIs e resultados principais, desvio ao BKS por instância e método, tabela com custos e destaques.
- **Comparação:** desvio médio ao BKS, taxa de soluções encontradas e tabela de todas as combinações.
- **Evolução:** curvas em degraus de melhor desvio ao BKS ao longo dos 3.600 segundos, com seleção de instância.
- **Vizinhanças:** evolução do tamanho κ e métricas de iteração CLQ / CAD / ROT.
- **Dados:** tabela de execuções com detalhes, exportação CSV e explicações dos indicadores.

Os arquivos são relidos quando o usuário clica em **Atualizar dados** ou automaticamente a cada 30 segundos enquanto a aba estiver visível. Novas instâncias e novas subpastas são descobertas usando a listagem padrão do `http.server`. Se ainda não houver `results.csv`, o dashboard tenta extrair um resumo do `checkpoint.json`.

**Limitações metodológicas:** solução ausente não é inviabilidade provada; BKS não necessariamente é ótimo global; MIP gap do solver e desvio ao BKS são medidas diferentes; apenas uma seed por combinação, de modo que comparações são descritivas. A média de desvio por método considera somente execuções que registraram solução viável e deve ser analisada junto à taxa de solução.

**Segurança:** execute o servidor com `--bind 127.0.0.1` para não compartilhar os arquivos do projeto pela rede local. O dashboard não grava nem altera os dados experimentais.
