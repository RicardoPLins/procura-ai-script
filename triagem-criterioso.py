#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
triagem-criterioso.py: triagem por TÍTULO + RESUMO, determinística, segundo o prompt-criterioso.md.

Implementa em Python, só com regras (expressões regulares e contagens), o que o prompt-criterioso.md
pede ao revisor. Não chama o Claude, não usa API, rede nem login. Dá sempre o mesmo resultado para
a mesma entrada. É autônomo: usa só a biblioteca padrão e não importa nenhum outro script do
projeto. Avalia todas as linhas da planilha e aplica os critérios ao título e ao resumo juntos.
A extração de sinais (vocabulário, componentes de SISTEMA × de MODELO, interações, IC8) é a mesma
do triagem_atualizada.py; muda a decisão.

O QUE O prompt-criterioso.md MUDA
  - Estudos secundários nunca são "yes": viram "maybe" (justificativa "Estudo secundário: ...").
  - IC7 vale para todos: o sistema precisa integrar duas ou mais modalidades; LLM/agentes/RAG só
    com texto -> NIC7.
  - IC10 (núcleo): LLM/MLLM como agente ou orquestrador, ou pipeline RAG; sem isso -> NIC10.
  - IC11 (proposta própria): o artigo propõe o seu próprio sistema; usar LLM/agentes/RAG existentes
    como ferramenta -> EC2.
  - NIC1 mais explícito (segurança/ataque, foco no dataset, técnica estreita); livros e capítulos -> N0.
  - "yes" só com os arquétipos B, C e D (A e E saíram).

AS REGRAS, NA ORDEM
  1. N0     não está em inglês, não é artigo, ou é livro/capítulo de livro
  2. NIC7   "multimodal" não computacional, ou sem dados multimodais, LLM ou agentes
  3. resumo ausente -> maybe
  4. estudo secundário -> maybe (revisão de domínio de aplicação -> EC2; fora dos temas -> NIC1)
  5. NIC7   estudo primário sem nenhum sinal multimodal (só texto)
  6. NIC1   segurança/ataque; foco no dataset sem sistema próprio com IC8 e IC10; técnica estreita
            sem sistema completo; avaliação de modelos existentes sem proposta própria
  7. NIC10  sistema sem LLM/MLLM como agente/orquestrador e sem RAG
  8. EC5    proposta só conceitual, sem implementação, resultados nem validação
  9. B, C, D  "yes" com IC7 (duas ou mais modalidades), IC8, IC10 e IC11, sem EC1
 10. EC1, EC2, NIC8  exclusões, nesta ordem (EC2 inclui falta de proposta própria, IC11)
 11. M      plausível, mas um critério obrigatório (IC7, IC8, IC10, IC11, EC1) não pôde ser decidido

ENTRADA
  Planilha CSV com colunas de título e resumo (padrão: title e abstract).
  Títulos repetidos são marcados como duplicata (EC3).

SAÍDA (padrão: <entrada>_triagem_criterioso.csv; use -o para outro nome)
  Todas as colunas originais e, no fim:
    duplicado_de, abstract_classification, abstract_code, abstract_ic, abstract_ec,
    abstract_justificativa, final_classification, criterios_decisivos
  e uma coluna por critério (IC1, IC2, IC3, IC4, IC5, IC7, IC8, IC9, IC10, IC11, EC1, EC2, EC5,
  N0, NIC1, NIC7, NIC8, NIC10) com "yes", "no" ou "?" (indecidível pelo título e resumo). Todos os
  critérios são avaliados, mesmo depois do motivo de exclusão; nos EC, NIC e N0, "yes" quer dizer
  que o motivo de exclusão se aplica. abstract_ic e abstract_ec listam os IC e EC com "yes".

USO
  python3 triagem-criterioso.py planilha.csv --simular
  python3 triagem-criterioso.py planilha.csv --amostra 50 --so-avaliados -o amostra.csv
  python3 triagem-criterioso.py planilha.csv
  python3 triagem-criterioso.py --titulo "..." --resumo "..."   # testa um artigo
"""
import argparse
import csv
import os
import re
import sys
import time
from collections import Counter

# =====================================================================================
# LIMITES
# =====================================================================================
MIN_RESUMO = 50           # caracteres; abaixo disso o resumo é considerado ausente
MAX_TECNICA = 3           # mais de 3 termos distintos de técnica de ML: vocabulário de treino domina
NIC1_MIN_ABS = 3          # NIC1: termos distintos de segurança/técnica estreita no resumo (sem estar no título)

# uma coluna por critério, com "yes", "no" ou "?" (prompt-criterioso.md, AVALIAÇÃO DE CADA CRITÉRIO)
CRITERIOS = ["IC1", "IC2", "IC3", "IC4", "IC5", "IC7", "IC8", "IC9", "IC10", "IC11",
             "EC1", "EC2", "EC5", "N0", "NIC1", "NIC7", "NIC8", "NIC10"]
COLUNAS_NOVAS = ["duplicado_de", "abstract_classification", "abstract_code", "abstract_ic",
                 "abstract_ec", "abstract_justificativa", "final_classification", "criterios_decisivos"]

DESCRICAO = {
    "B": "sistema multimodal baseado em agentes LLM/MLLM ou em LLM que orquestra ferramentas/modelos",
    "C": "framework/plataforma/pipeline/arquitetura de sistema multimodal com núcleo LLM-agente/orquestrador ou RAG",
    "D": "recuperação aumentada (RAG) com entradas não textuais/heterogêneas e saída em texto",
    "M": "estudo secundário (tratado à parte) ou critério obrigatório não decidido pelo título e resumo",
    "N0": "não está em inglês, não é artigo, ou é livro/capítulo de livro",
    "NIC7": "não usa duas ou mais modalidades de dados (inclui LLM/agentes/RAG só com texto)",
    "NIC1": "contribuição não arquitetural (dataset, avaliação, segurança/ataque ou técnica estreita)",
    "NIC10": "núcleo do sistema não é LLM/MLLM como agente/orquestrador nem pipeline RAG",
    "EC1": "modelo de ML puro ou só arquitetura de modelo, sem arquitetura de sistema",
    "EC2": "foco só na aplicação de domínio, ou uso de LLM/agentes/RAG existentes sem sistema próprio",
    "EC3": "duplicata de outro artigo da planilha",
    "EC5": "proposta só conceitual, sem implementação nem validação",
    "NIC8": "propõe sistema/framework, mas sem arquitetura de sistema identificável",
}


def rx(padrao):
    return re.compile(padrao, re.I)


# =====================================================================================
# VOCABULÁRIO
# =====================================================================================
# ---- N0: registro que não é artigo, ou título que não está em inglês
NAO_ARTIGO = rx(r"^\s*(full issue|contents|table of contents|index|preface|foreword|front matter|back matter|"
                r"in this issue|masthead|cover|author index|subject index)\b|\bproceedings of\b|"
                r"\b(guest )?editorial\b|\berratum\b|\bcorrigendum\b|\bcorrection to\b|\bretracted\b|"
                r"\bretraction (note|notice)\b|\bmessage from the\b|\bkeynote\b|"
                r"\bintroduction to the special issue\b")
PALAVRAS_EN = set("the of and for in on with a an to from by via using towards toward is are based "
                  "through into at as its their".split())
PALAVRAS_OUTRAS = set("de la le les des du pour et une un dans avec par sur au aux est el los las del para "
                      "una con por y della delle degli nel nella der die das und für mit von zur zum ein "
                      "eine im dos em com uma".split())

# ---- NIC7: "multimodal" em sentido não computacional
MM_NAO_COMPUTACIONAL = rx(
    r"\b(multi-?modal|inter-?modal)\s+(public |urban |freight |passenger )?(transport\w*|freight|logistics?|"
    r"mobility|travel\w*|transit|trips?|routes?|routing|journeys?|network design|supply chains?|"
    r"optimi[sz]ation|functions?|problems?|distributions?|posteriors?|densit(y|ies)|analgesia|pain|"
    r"therapy|therapies|treatment|rehabilitation|literacy|literacies|discourse|pedagog\w*|teaching|"
    r"composition|semiotic\w*)\b|\bintermodal\b|\bniching\b|\bmulti-?modal multi-?objective\b")
COMPUTACIONAL = rx(r"\b(deep learning|machine learning|neural networks?|transformers?|artificial intelligence|"
                   r"\bai\b|computer vision|llms?|language models?|classifier|detection model)\b")

# ---- Multimodalidade
MM_MODELO = rx(r"\b(mllms?|m-?llms?|mm-?llms?|vlms?|lvlms?|lmms?|vllms?|vlas?|multi-?modal (large )?(language )?models?|"
               r"multi-?modal foundation models?|large multi-?modal models?|vision[- ](and[- ])?language(-action)?( models?)?|"
               r"visual[- ]language models?|large vision|gpt-?4v|gpt-?4o|llava\w*|blip-?2?|clip|flamingo|"
               r"qwen\d*(\.\d+)?-?vl|gemini|audio[- ]language models?|speech[- ]language models?|"
               r"video[- ]?llms?|omni-?modal|any-to-any|text-to-(image|video|audio|speech|3d)|"
               r"(image|video|speech|audio)-to-text|image[- ]text|text[- ]image|video[- ]text|text[- ]video|"
               r"audio[- ]visual|audiovisual|visual question answering|vqa|image captioning|video captioning)\b")
MM_PALAVRA = rx(r"\b(multi-?modal(ity|ities)?|cross-?modal(ity)?|multi-?sensor|sensor fusion|modalit(y|ies)|"
                r"heterogeneous (data|sources|inputs|modalities|information))\b")
GRUPOS_MODALIDADE = {
    "texto": rx(r"\b(text|texts|textual|captions?|natural language|transcripts?|clinical notes|"
                r"(radiology|medical|clinical) reports?|language instructions?)\b"),
    "visual": rx(r"\b(images?|imagery|imaging|visual|vision|videos?|photos?|photographs?|frames|scenes?|"
                 r"x-?rays?|mri|ct scans?|ultrasound|histopatholog\w*|whole[- ]slide|fundus|dermoscop\w*|"
                 r"satellite|remote sensing|infrared|thermal|rgb|depth maps?|charts?|screenshots?|gui|"
                 r"diagrams?|figures?|sketch\w*|document images?|visually[- ]rich|pdfs?)\b"),
    "audio": rx(r"\b(audio|speech|acoustic|voice|sounds?|music|spoken)\b"),
    "sensor": rx(r"\b(lidar|radar|point clouds?|imu|sensors?|eeg|ecg|emg|physiological|wearables?|tactile|"
                 r"haptic|gps|trajector(y|ies)|3d)\b"),
    "estruturado": rx(r"\b(tabular|tables?|time[- ]series|knowledge graphs?|graphs?|ehrs?|electronic health records?|"
                      r"structured data|molecul\w*|genomic\w*|omics|proteins?)\b"),
}

# ---- LLM e agentes
LLM_AMPLO = rx(r"\b(llms?|large language models?|language models?|foundation models?|gpt(-?\d[\w.]*)?|chatgpt|"
               r"generative ai|gen-?ai|claude|llama\d*|mistral|qwen\w*|deepseek\w*|gemini|palm|bert|t5|"
               r"prompt(s|ing)?|in-context learning|chain-of-thought|instruction[- ]tun\w*|"
               r"retrieval-augmented|rag|mllms?|vlms?|lmms?|lvlms?|copilots?)\b")
LLM_ESTRITO = rx(r"\b(llms?|m-?llms?|mllms?|vlms?|lvlms?|lmms?|large language models?|large multi-?modal models?|"
                 r"multi-?modal large language models?|vision[- ]language models?|foundation models?|"
                 r"gpt(-?\d[\w.]*)?|chatgpt|generative ai|claude|llama\d*|qwen\w*|deepseek\w*|gemini|mistral)\b")
AGENTE = rx(r"\b(agents?|agentic|multi-?agents?)\b")
AGENTE_NAO_COMPUTACIONAL = rx(r"\b(contrast|imaging|therapeutic|chemotherapeutic|antimicrobial|antibacterial|anticancer|"
                              r"antiviral|antifungal|pharmacological|biological|chemical|theranostic|targeting|"
                              r"delivery|reducing|oxidizing|infectious|causative|anesthetic|anaesthetic|"
                              r"travel|real estate|insurance|change|healing|blocking) agents?\b")
AGENTE_NAO_LLM = rx(r"\b(reinforcement learning|deep q|q-learning|marl|multi-agent reinforcement|path planning|"
                    r"route planning|scheduling|resource allocation|meta-?learning|agent-based (models?|modell?ing|"
                    r"simulations?)|swarm|consensus|formation control|predict\w*|optimi[sz]ation)\b")
PADRAO_TITULO = rx(r"\b(design patterns?|architectural patterns?|cognitive architectures?|agent architectures?|"
                   r"reference architectures?|cognitive patterns?|cognitive paradigms?)\b")
COGNITIVO = rx(r"\b(cognitive|cognition|reasoning paradigms?|paradigms?|neuro-?symbolic|world models?|"
                r"artificial general intelligence|agi|metacognit\w*)\b")

# ---- LLM orquestrador (B, alternativa b). O prompt pede: "o resumo descreve o LLM/MLLM como
#      controlador/orquestrador que planeja, gera um programa/código ou seleciona e invoca pelo menos 2
#      ferramentas ou modelos especialistas, com o fluxo entre eles". Por isso o papel de controlador
#      precisa aparecer NA MESMA FRASE que o LLM, os alvos precisam ser ferramentas/modelos no plural
#      e o resumo precisa descrever a execução (fluxo) e propor o sistema.
_LLM = (r"(llms?|m-?llms?|mllms?|large language models?|large multi-?modal models?|chatgpt|gpt-?\d[\w.-]*|"
        r"\w+gpt|code[- ]generation models?|claude|llama[\w.-]*|qwen[\w.-]*|deepseek[\w.-]*|gemini)")
LLM_NA_FRASE = rx(r"\b" + _LLM + r"\b")
_ALVO = r"(models|experts|tools|apis|modules|routines|functions|subroutines)"
CONTROLADOR = [
    # o LLM atua como controlador/orquestrador/planejador
    rx(r"\b" + _LLM + r"\b(\W+\S+){0,3}?\s+(act|acts|acting|serve|serves|serving|function|functions|work|works)\s+as\s+"
       r"(a |an |the )?([\w-]+\s+){0,2}?(controller|orchestrator|planner|coordinator|brain|dispatcher|hub|manager)\b"),
    # usa o LLM para planejar / gerar / selecionar / compor / invocar
    rx(r"\b(use|uses|used|using|leverag\w*|employ\w*|utiliz\w*|exploit\w*|harness\w*|prompt\w*)\s+(\S+\s+){0,6}?"
       + _LLM + r"\b(\s+\S+){0,6}?\s+to\s+(plan|conduct task planning|generate|write|produce|select|choose|compose|"
       r"decompose|invoke|call|orchestrate|coordinate|manage|connect|control|dispatch|route)\b"),
    # o LLM gera um programa/código
    rx(r"\b" + _LLM + r"\b(\W+\S+){0,4}?\s+(generat\w*|writ\w*|produc\w*|synthesi[sz]\w*)\s+([\w-]+\s+){0,3}?"
       r"(programs?|code|scripts?)\b"),
    # integra/combina/conecta o LLM com ferramentas ou modelos
    rx(r"\b(integrat\w*|combin\w*|connect\w*|incorporat\w*|augment\w*|equip\w*|coupl\w*)\s+(\S+\s+){0,3}?" + _LLM +
       r"\b(\s+\S+){0,3}?\s+with\s+(\S+\s+){0,4}?" + _ALVO + r"\b"),
    # incorpora/integra vários modelos ou ferramentas (o LLM precisa estar na mesma frase)
    rx(r"\b(incorporat\w*|integrat\w*|combin\w*|orchestrat\w*|coordinat\w*)\s+(several|multiple|various|different|"
       r"diverse|numerous|a pool of|a set of)\s+([\w-]+\s+){0,3}?" + _ALVO + r"\b"),
]
FERRAMENTAS_INVOCADAS = rx(r"\b((several|multiple|various|different|diverse|numerous|existing|off-the-shelf|specialized|"
                           r"specialised|external|expert|available)\s+([\w-]+\s+){0,3}?" + _ALVO + r"|"
                           r"pool of\s+([\w-]+\s+){0,2}?experts|"
                           r"(vision|visual|ai|foundation|vision-and-language|vision-language|expert|specialist|"
                           r"computer vision|image processing)\s+(foundation\s+)?(models|experts|tools|routines)|"
                           r"python functions)\b")
EXECUCAO = rx(r"\b(execut\w*|invok\w*|then|subsequent\w*|in turn|feedback|multi-?steps?|"
              r"collaborat\w*|summari[sz]\w* the (response|results?)|intermediate outputs?)\b")
PROPOSTA = rx(r"\b(we|this (paper|work|study)|here,? we)\s+(\w+\s+){0,2}?(propose|present|introduce|develop|design|"
              r"build|construct|devise|implement|create)(s|d|ed)?\b")


def frase_controlador(resumo):
    """Primeira frase em que o LLM aparece no papel de controlador/orquestrador, ou ''."""
    for frase in re.split(r"(?<=[.!?])\s+", resumo):
        if LLM_NA_FRASE.search(frase) and any(r.search(frase) for r in CONTROLADOR):
            return frase
    return ""


# ---- Estudo secundário (A)
FALSA_REVISAO = rx(r"\b(peer|code|product|app|user|customer|online|movie|hotel|restaurant|consumer) reviews?\b|"
                   r"\breviews? (generation|mining|classification|analysis|helpfulness|summari\w*|ratings?|"
                   r"sentiment|comments?|texts?)\b|\breviewers?\b|"
                   r"\b(for|in|of|automat\w*|screening|assist\w*|accelerat\w*|support\w*)\s+(the\s+)?"
                   r"(systematic\s+|literature\s+|scoping\s+)+reviews?\b|"
                   r"\btaxonomy[- ](aware|guided|based|driven|expansion|induction|completion|construction|"
                   r"learning|generation)\b")
REVISAO_FORTE_TITULO = rx(r"\b(surveys?|review|reviews|reviewing|taxonom(y|ies)|overview|sok|"
                          r"systemati[sz]ation of knowledge|road-?maps?|mapping study|systematic mapping|"
                          r"literature|tutorial|primer)\b")
REVISAO_FRACA_TITULO = rx(r"\b(perspectives?|challenges|opportunities|future directions|research directions|"
                          r"recent (advances|advancements|progress|developments)|advances in|state[- ]of[- ]the[- ]art|"
                          r"trends|landscape|outlook|position paper)\b")
REVISAO_RESUMO = rx(r"\b(this|our|the present) (paper |article |work |study |chapter )?(survey|review|overview|tutorial|"
                    r"sok|taxonomy|systematic (literature )?review|scoping review|mapping study)\b|"
                    r"\bwe (comprehensively |systematically |thoroughly |extensively |first |also |then |further )?"
                    r"(survey|review|summari[sz]e|categori[sz]e|synthesi[sz]e|taxonomi[sz]e|organi[sz]e|overview)\b|"
                    r"\b(comprehensive|systematic|extensive|in-depth|thorough|structured|critical) "
                    r"(literature )?(survey|review|overview)\b|\btaxonomy (of|for)\b|"
                    r"\bwe (propose|present|introduce|develop|provide) a (new |novel |unified |comprehensive |"
                    r"systematic )?taxonomy\b|\bsystematic (literature )?review\b|\bscoping review\b|"
                    r"\bmapping study\b|\bsystemati[sz]ation of knowledge\b")
ORGANIZACAO_A = rx(r"\b(architectur\w*|frameworks?|taxonom\w*|paradigms?|design patterns?|patterns?|components?|"
                   r"modular\w*|pipelines?|workflows?)\b")
METODO_A = rx(r"\b(selection criteria|inclusion criteria|we (select|selected|collect|collected|screen\w*|"
              r"identif\w*)|\d+ (papers|studies|articles|works|publications|systems|frameworks)|compar\w*|"
              r"benchmark\w*|evaluat\w*|analy[sz]\w*|systematic\w*|prisma|meta-?analys\w*)\b")
SINTESE_PADROES = rx(r"\b(identif\w*|analy[sz]\w*|catalog\w*|organi[sz]\w*|compar\w*|examin\w*|characteri[sz]\w*|"
                     r"synthesi[sz]\w*|categori[sz]\w*)\b[^.]{0,80}\b(patterns?|architectures?|paradigms?)\b")
DOMINIO = rx(r"\b(medical|medicine|clinical|health\w*|patients?|diseases?|diagnos\w*|cancers?|radiolog\w*|"
             r"patholog\w*|surg\w*|hospitals?|agricultur\w*|crops?|farming|transport\w*|traffic|"
             r"autonomous driving|vehicles?|energy|power grids?|financ\w*|stocks?|education\w*|students?|"
             r"classrooms?|legal|law|manufactur\w*|industrial|industry|construction|remote sensing|e-commerce|"
             r"retail|marketing|sports?|tourism|mental health|depress\w*|emotions?|sentiment)\b")
TEMA_ARQUITETURAL_TITULO = rx(r"\b(architectur\w*|frameworks?|agents?|agentic|design patterns?|paradigms?|"
                              r"systems? design|engineering)\b")

# ---- Declaração de framework/sistema (C/E) e de modelo (EC1)
VERBO_PROPOR = (r"(propose|present|introduce|develop|design|build|construct|devise|implement|create|"
                r"establish|put forward|offer)(s|d|ed)?")
DECLARA_FRAMEWORK = rx(r"\b(we|this (paper|work|study|article)|our (work|paper)|here,? we)\s+(\w+\s+){0,2}?"
                       + VERBO_PROPOR + r"\b(?P<meio>[^.;]{0,80}?)\b(?P<obj>frameworks?|systems?|architectures?|"
                       r"pipelines?|platforms?|toolkits?|toolbox(es)?|infrastructures?|middleware|workflows?|"
                       r"engines?|librar(y|ies))\b")
DECLARA_FRAMEWORK_PASSIVA = rx(r"\b(a|an)\s+(?P<meio>(\S+\s+){0,5}?)(?P<obj>framework|system|architecture|pipeline|"
                               r"platform|toolkit)\s+(is|was|has been)\s+(proposed|presented|introduced|"
                               r"developed|designed|built|implemented)\b")
DECLARA_FRAMEWORK_APOSTO = re.compile(r"\b[A-Z][\w-]*[A-Z0-9][\w-]*,\s+(a|an)\s+(?P<meio>(\S+\s+){0,5}?)"
                                      r"(?P<obj>[Ff]ramework|[Ss]ystem|[Aa]rchitecture|[Pp]ipeline|[Pp]latform|"
                                      r"[Tt]oolkit)\b")
OBJETO_RUIM = rx(r"\b(networks?|net|models?|methods?|approach(es)?|algorithms?|modules?|mechanisms?|layers?|"
                 r"attention|loss|losses)\b")
FRAMEWORK_DE_TECNICA = rx(r"\b(contrastive|distillation|pre-?training|fine-?tuning|training|learning|alignment|"
                          r"adaptation|augmentation|optimi[sz]ation|evaluation|benchmarking|unlearning|"
                          r"regulari[sz]ation|self-?supervised|semi-?supervised|curriculum|meta-?learning|"
                          r"reinforcement|rl|attack|defen[cs]e|compression|quantization)\b")
DECLARA_MODELO = rx(r"\b(we|this (paper|work|study)|here,? we)\s+(\w+\s+){0,2}?" + VERBO_PROPOR +
                    r"\b[^.;]{0,60}?\b(a|an|the|our)\s+(\S+\s+){0,4}?(network|net|model|method|approach|algorithm|"
                    r"module|mechanism|loss|attention|strategy|technique|scheme|classifier|detector|"
                    r"transformer|encoder)\b")
FRAMEWORK_TITULO = rx(r"\b(frameworks?|systems?|architectures?|pipelines?|platforms?|toolkits?|toolbox|"
                      r"infrastructures?|middleware|workflows?|engines?|librar(y|ies))\b")
SISTEMA_C = rx(r"\b(platforms?|toolkits?|toolbox(es)?|infrastructures?|middleware|librar(y|ies)|engines?|"
               r"system architecture|software)\b")

# ---- Componentes, organização e fluxo
COMPONENTE_NOMEADO = rx(r"\b(planner|planning module|executor|execution module|memory|memories|orchestrator|"
                        r"orchestration (layer|module)|router|controller|coordinator|manager|dispatcher|"
                        r"tool library|tools?|retriever|indexer|re-?ranker|generator|verifier|critic|reflector|"
                        r"reflection module|perception module|reasoning module|action module|encoders?|decoders?|"
                        r"fusion (module|layer|block|network)|knowledge base|vector (store|database)|database|"
                        r"scheduler|monitor|evaluator|simulator|interface|api|backbone|projector|adapter "
                        r"module|policy module|world model)\b")
COMPONENTE_GENERICO = rx(r"\b(modules?|components?|layers?|stages?|branch(es)?|blocks?|units?|sub-?systems?|"
                         r"sub-?networks?|phases?|steps)\b")
VARIOS_COMPONENTES = rx(r"\b(two|three|four|five|six|seven|multiple|several|\d+) (specialized |specialised |key |"
                        r"core |main |distinct |collaborative |dedicated )?(modules|components|agents|stages|"
                        r"branches|layers|sub-?systems|sub-?networks|parts|phases|roles)\b")
TERMO_ARQUITETURA = rx(r"\b(architectur\w*|frameworks?|pipelines?|workflows?|modular\w*|components?|platforms?|"
                       r"taxonom\w*|paradigms?|design patterns?|end-to-end|systems?|system paradigms?|"
                       r"controllers?|modules?|apis?|interfaces?|modular programs?)\b")
FLUXO = rx(r"\b(then|subsequently|finally|first(ly)?|next|feeds?|passe[sd]|forward(s|ed)?|routes?|interact\w*|"
           r"collaborat\w*|communicat\w*|coordinat\w*|orchestrat\w*|connect\w*|integrat\w*|loops?|"
           r"iterativ\w*|delegat\w*|sequential\w*|hierarch\w*|in parallel|feedback)\b")
ENTRADA = rx(r"\b(takes?|taking|receives?|accepts?|ingests?|inputs?|given|encod\w*|extract\w*|captur\w*|"
             r"from (the )?(images?|videos?|audio|text|speech|sensors?)|processes|perceiv\w*)\b")
FUSAO = rx(r"\b(fus(e|es|ed|ing|ion)|integrat\w*|combin\w*|merg\w*|cross-?attention|joint\w*|unif(y|ies|ied))\b")
SAIDA = rx(r"\b(outputs?|produces?|generates?|predicts?|yields?|returns?|answers?|responses?|classif\w*|"
           r"detect\w*|segment\w*|recogni[sz]\w*|decisions?|reports?|captions?|summar\w*|forecast\w*|"
           r"diagnos\w*|actions?)\b")
ENGENHARIA = rx(r"\b(deploy\w*|serving|latency|throughput|scalab\w*|maintainab\w*|software engineering|"
                r"microservices?|cloud|edge devices?|on-device|infrastructure|mlops|llmops|"
                r"requirements engineering|software quality|software architecture|interoperab\w*|"
                r"extensib\w*|reusab\w*)\b")

# ---- Validação: cada categoria conta 1 sinal
VALIDACAO = {
    "experimentos": rx(r"\b(experiment\w*|extensive (evaluation|tests?)|evaluated on|empirical\w*)\b"),
    "datasets": rx(r"\b(datasets?|data sets?|benchmarks?|corpus|corpora)\b"),
    "métricas": rx(r"\b(accuracy|f1|auc|bleu|rouge|cider|map|miou|recall|precision|success rate|"
                   r"\d+(\.\d+)?\s?%|metrics?)\b"),
    "baselines": rx(r"\bbaselines?\b"),
    "ablação": rx(r"\bablat\w*"),
    "estado da arte": rx(r"\b(state-of-the-art|sota|outperform\w*|surpass\w*|compared (with|to)|"
                         r"superior (performance|to))\b"),
    "implementação": rx(r"\b(implement\w*|prototype\w*)\b"),
    "código aberto": rx(r"\b(github|open-?source\w*|publicly available|code (is|are|will be) (available|released)|"
                        r"code and (data|models?))\b"),
    "estudo de usuário": rx(r"\b(user stud(y|ies)|participants|human evaluation|usability)\b"),
    "implantação": rx(r"\b(deployed|in production|real-world (deployment|use|setting)|field (test|trial|study))\b"),
}

# ---- Técnica de ML (EC1): cada categoria conta 1 termo distinto
TECNICA_ML = {
    "perda": rx(r"\blosse?s?\b"),
    "contrastivo": rx(r"\bcontrastive\b"),
    "destilação": rx(r"\bdistill\w*"),
    "pré-treino": rx(r"\bpre-?train\w*"),
    "fine-tuning": rx(r"\bfine-?tun\w*"),
    "regularização": rx(r"\bregulari[sz]\w*"),
    "auto-supervisão": rx(r"\bself-?supervis\w*"),
    "few/zero-shot": rx(r"\b(few|zero)-?shot\b"),
    "aumento de dados": rx(r"\b(data )?augmentation\b"),
    "adaptação de domínio": rx(r"\bdomain adaptation\b"),
    "meta-aprendizado": rx(r"\bmeta-?learning\b"),
    "adapter/LoRA": rx(r"\b(adapters?|lora)\b"),
    "alinhamento": rx(r"\balign\w*"),
    "atenção": rx(r"\b(self-|cross-)?attention\b"),
    "Mamba/state-space": rx(r"\b(mamba|state[- ]space)\b"),
}
TECNICA_TITULO = rx(r"\b(distill\w*|contrastive|alignment|aligning|fine-?tuning|pre-?training|prompt (tuning|learning)|"
                    r"losse?s?|augmentation|self-?supervised|domain adaptation|knowledge transfer|"
                    r"attention|regulari[sz]\w*)\b")

# ---- EC1: sinais de treino/rede, e de sistema sem treino que compõe modelos prontos
SINAL_TREINO_REDE = rx(r"\b(networks?|losse?s?|weights|train(ed|ing|s)?|layers?|attention|fine-?tun\w*|pre-?train\w*|"
                       r"backpropagation|optimi[sz]\w* the (model|network))\b")
SEM_TREINO = rx(r"\b(without (any )?(task-specific |further |joint |additional )?training|no (further |additional |"
                r"task-specific )?training|training-free|avoids? the need for (any )?(task-specific )?training|"
                r"off-the-shelf|requires? no (further |additional )?training|zero training)\b")

# ---- EC5: o resumo descreve as etapas de execução do sistema ou relata resultados
EXECUCAO_OU_RESULTADO = rx(r"\b(execut\w*|achiev\w*|results?|outperform\w*|demonstrat\w*|experiments?|evaluat\w*|"
                           r"benchmark\w*|perform(s|ed)? (task|the)|we (build|built|implement\w*|use|deploy\w*))\b")

# ---- RAG (D)
RAG_DE_VERDADE = rx(r"\b(rag|\w+-rag|retrieval-?augmented|retrieval augmented|retrieve-and-(generate|read)|"
                    r"retrieval-?enhanced|knowledge retrieval|memory retrieval|retrieved (knowledge|context|evidence|"
                    r"documents?|passages?|information))\b|\b\w+rag\b")
MENCAO_RECUPERACAO = rx(r"\b(rag|\w+rag|retriev\w*|re-?rank\w*|vector (database|store|search)|knowledge base)\b")
TAREFA_RECUPERACAO = rx(r"\b(image|video|text|cross-?modal|multi-?modal|sketch(-based)?|person|moment|composed image|"
                        r"text-video|text-image|image-text|audio|music) (retrieval|search)\b|\bhashing\b")
SAIDA_TEXTO = rx(r"\b(answers?|answering|question answering|qa|responses?|text|textual|reports?|captions?|"
                 r"summar\w*|explanations?|generat\w*)\b")
COMPONENTE_RAG = rx(r"\b(retriever|indexer|index|re-?ranker|generator|memory|router|knowledge base|vector "
                    r"(store|database)|encoder|reader|planner|verifier|chunk\w*)\b")

# ---- NIC1
DATASET_PRINCIPAL = rx(r"\b(we|this (paper|work|study))\s+(\w+\s+){0,2}?(introduce|present|construct|build|release|"
                       r"curate|collect|create|propose|contribute|annotate)[sd]?\b[^.]{0,60}\b(benchmark|dataset|"
                       r"data set|corpus|testbed|leaderboard|evaluation suite)\b")
DATASET_TITULO = rx(r"^[^:]{0,60}\b(benchmark|dataset|corpus|bench)\b|\b(a|an) (new |novel |large-scale |"
                    r"comprehensive )?(benchmark|dataset|corpus)\b")
AVALIACAO_RESUMO = rx(r"\b(we|this (paper|study|work))\s+(\w+\s+){0,2}?(evaluate|assess|benchmark|investigate|examine|"
                      r"analy[sz]e|compare|probe|study|explore whether|measure|audit)\b[^.]{0,80}\b(capabilit\w*|"
                      r"abilit\w*|performance|limitations?|behaviou?r|robustness|reliability|existing|current|"
                      r"models?|llms?|mllms?|vlms?|gpt\w*|chatgpt|gemini)\b")
AVALIACAO_TITULO = rx(r"^\s*(a |an )?(systematic |comprehensive |empirical |comparative |critical )?(evaluat\w*|"
                      r"assess\w*|benchmarking|comparing|comparison|investigat\w*|examin\w*|probing|measuring|"
                      r"auditing|testing|exploring)\b|^\s*(can|are|do|does|is|how (well|far|good))\b|"
                      r"\?\s*$|\b(empirical|comparative|exploratory|evaluation|pilot) (study|analysis)\b|"
                      r"\bperformance of\b|\bvs\.?\s|\bversus\b")
SEGURANCA = rx(r"\b(jailbreak\w*|adversarial (attacks?|examples?|robustness|perturbations?)|backdoor\w*|poison\w*|"
               r"red[- ]team\w*|hallucinat\w*|bias(es|ed)?|fairness|safety|unsafe|harmful|toxic\w*|privacy|"
               r"membership inference|watermark\w*|prompt injection|robustness|vulnerab\w*|attacks?|deepfakes?)\b")
TECNICA_ESTREITA = rx(r"\b(prun\w*|quantiz\w*|token (compression|pruning|merging|reduction)|visual tokens?|"
                      r"kv[- ]?cache|speculative decoding|decoding (strateg\w*|methods?)|fine-?tun\w*|lora|peft|"
                      r"parameter-efficient|dpo|rlhf|preference (optimi[sz]ation|alignment)|reward models?|grpo|"
                      r"ppo|instruction tuning|model compression|knowledge distillation|model merging|"
                      r"unlearning|model editing)\b")

# ---- EC5
CONCEITUAL = rx(r"\b(position paper|vision paper|conceptual (framework|model|architecture|analysis|paper)|we argue|"
                r"we envision|we advocate|we posit|we contend|we outline|we discuss|we reflect|"
                r"theoretical (framework|analysis)|blueprint|research agenda|call to action|manifesto)\b")


# ---- ARQUITETURA DE SOFTWARE × ARQUITETURA DE MODELO
# Componentes do SISTEMA: organização, no nível do sistema, de um sistema baseado em IA
COMPONENTE_SISTEMA = rx(
    r"\b(planner|planning (module|agent|component)|executor|execution (module|engine|agent)|"
    r"memory (module|bank|store|system|component|manager)|(long|short)-term memory|orchestrator|"
    r"orchestration (layer|module|engine|component)|(query|task|model|agent|semantic|tool) router|"
    r"controller|coordinator|dispatcher|scheduler|tool library|tools|toolkits?|tool (calls?|invocation|use|usage|set)|retrievers?|indexer|"
    r"re-?rankers?|search engines?|(response|answer|text|report|code|caption|query) generator|"
    r"generator (module|component|agent)|generation (module|component)|verifier|"
    r"critic (agent|module|model)|reflector|reflection (module|agent)|perception (module|agent)|"
    r"reasoning (module|agent|engine)|action (module|agent)|decision (module|engine)|"
    r"knowledge bases?|vector (stores?|databases?|index(es)?|db)|databases?|data (layer|lake|store|pipeline)|"
    r"apis?|(user |graphical |web |chat |conversational |natural language )?interfaces?|front-?end|"
    r"back-?end|servers?|web services?|cloud services?|microservices?|service layer|middleware|gateway|"
    r"caching layer|dashboard|chatbot|plug-?ins?|(serving|inference|execution|runtime) (engine|system|"
    r"layer|framework)|sandbox|simulator|environment interface|prompt (manager|library|templates?)|"
    r"(dialogue|dialog|state|context) manager|workflow engine|rule engine|program executor|"
    r"python interpreter|code interpreter)\b")
# agentes com papel e modelos especialistas usados pelo sistema também são componentes do sistema
COMPONENTE_AGENTE = rx(
    r"\b(director|leader|lead|manager|planner|planning|executor|execution|critic|reviewer|coordinator|"
    r"router|supervisor|master|worker|expert|specialist|role-specific|role-playing|specialized|specialised|"
    r"vision|visual|perception|reasoning|memory|tool|search|retrieval|verification|verifier|reflection|"
    r"summari[sz]\w*|diagnostic|analysis|decision|action|evaluation|evaluator|coding|coder|writer|reader|"
    r"domain|task|orchestrat\w*|central|sub)(-| )(llm |mllm |vlm )?agents?\b|"
    r"\b(specialized|specialised|specialist|expert|off-the-shelf|external|domain-specific) "
    r"(vision |visual |ai |foundation |language )?(models|experts|tools)\b|"
    r"\b(vision|visual|ai|foundation) (foundation )?(models|experts|tools)\b|"
    r"\bpool of ([\w-]+ ){0,2}?experts\b")
# codificadores de modalidade: componente de sistema só quando há outro componente de sistema
ENCODER_MODALIDADE = rx(r"\b((modality|modality-specific|image|visual|vision|video|audio|speech|text|textual|"
                        r"language|point cloud|lidar|sensor|multi-?modal) encoders?)\b")
# Componentes de MODELO: topologia interna da rede neural
COMPONENTE_MODELO = rx(
    r"\b(layers?|branch(es)?|blocks?|fusion (modules?|layers?|blocks?|networks?|mechanisms?|strateg(y|ies)|"
    r"heads?)|(self-|cross-|co-|multi-head |dual )?attention( mechanisms?| modules?| layers?| blocks?)?|"
    r"q-?formers?|backbones?|projectors?|projection (layers?|heads?)|adapters?|heads?|sub-?networks?|"
    r"gating( mechanisms?| networks?)?|embedding layers?|transformer (layers?|blocks?|encoders?|decoders?)|"
    r"encoders?|decoders?|encoder-decoder|convolution(al)?( layers?| networks?)?|cnns?|lstms?|grus?|"
    r"mixture[- ]of[- ]experts|moe|perceiver|resampler|bottleneck|residual connections?|"
    r"pooling( layers?)?|feed-?forward( networks?| layers?)?|mlps?|graph (convolution|neural network)s?|"
    r"gnns?|vision transformers?|vits?)\b")
# Componentes AMBÍGUOS: não dá para saber se são do sistema ou internos da rede
COMPONENTE_AMBIGUO = rx(r"\b(modules?|components?|stages?|units?|sub-?systems?|parts|phases?)\b")
# INTERAÇÕES entre componentes (procuradas numa frase que cita componente de sistema)
INTERACAO = rx(
    r"\b(then|subsequently|finally|next|feeds?|fed|feeding|pass(es|ed|ing)?|forward(s|ed|ing)?|rout(e|es|ed|ing)|"
    r"interact\w*|collaborat(e|es|ed|ing|ion)|communicat\w*|coordinat(e|es|ed|ing|ion)|orchestrat(e|es|ed|ing|ion)|"
    r"connect\w*|integrat\w*|combin\w*|"
    r"loops?|iterativ\w*|delegat\w*|dispatch(es|ed|ing)?|sequential\w*|hierarch\w*|in parallel|feedback|"
    r"call(s|ed|ing)?|invok\w*|quer(y|ies|ied|ying)|send(s|ing)?|sent|receiv\w*|retriev(e|es|ed|ing)|return(s|ed|ing)?|"
    r"exchang\w*|shar(e|es|ed|ing)|guid(e|es|ed|ing)|supervis(e|es|ed|ing|ion)|control(s|led|ling)|manag(e|es|ed|ing)|"
    r"direct(s|ed|ing)|trigger\w*|assign\w*|select(s|ed|ing)?|plan(s|ned)?|us(e|es|ed|ing)|"
    r"leverag\w*|employ\w*|equip\w*|augment\w*|interfac(e|es|ed|ing) with|work(s|ing)? together|"
    r"message passing|pipeline|workflow|flow(s|ing)?)\b")
# "evaluation framework": framework de avaliação, que o prompt aceita em C se houver IC8
FW_AVALIACAO = rx(r"\b(evaluation|benchmarking|assessment) (framework|pipeline|platform|toolkit)s?\b")
# a declaração "architecture" só é arquitetura de SISTEMA com componentes de sistema
ESTILO_ARQUITETURAL = rx(r"\b(layered|microservices?|client-server|event-driven|service-oriented|soa|"
                         r"pipe-and-filter|blackboard|publish-subscribe|pub/sub|plug-?in architecture|"
                         r"reference architectures?|architectural (styles?|patterns?|decisions?|tactics?)|"
                         r"design (decisions?|patterns?|trade-?offs?)|trade-?offs?|quality attributes?)\b")

# ---- prompt-criterioso.md
# N0: livro ou capítulo de livro
LIVRO = rx(r"\b(this|the present|our) (book|chapter|volume)\b|\bin this (book|chapter)\b|^\s*chapter\s+\d+")
# IC11: o artigo propõe/apresenta o seu próprio sistema
PROPOSTA_PROPRIA = rx(r"\b(we|our|this (paper|work|study|article|demo)|here,? we|in this (paper|work))\b[^.]{0,80}?"
                      r"\b(propose|present|introduce|develop|design|build|construct|devise|implement|create|"
                      r"describe|report|demonstrate|leverage|use|employ|explore|investigate)\w*|"
                      r"\bour (solution|approach|system|framework|method|agent|pipeline)\b")


# =====================================================================================
# UTILITÁRIOS
# =====================================================================================
def normalizar(txt):
    return re.sub(r"\s+", " ", (txt or "").replace("&amp;", "&")).strip()


def trecho(regex, texto, largura=60):
    """Primeiro trecho do texto que aciona a regex, para citar na justificativa."""
    m = regex.search(texto or "")
    if not m:
        return ""
    t = normalizar(m.group(0)).strip(" .,;:")
    if len(t) > largura:
        t = t[:largura].rsplit(" ", 1)[0] + "…"
    return f"“{t}”"


def distintos(regex, texto):
    return {normalizar(m.group(0)).lower().rstrip("s") for m in regex.finditer(texto or "")}


def nao_ingles(titulo):
    palavras = re.findall(r"[a-zà-ÿ']+", titulo.lower())
    if not palavras:
        return False
    en = sum(p in PALAVRAS_EN for p in palavras)
    outras = sum(p in PALAVRAS_OUTRAS and p not in PALAVRAS_EN for p in palavras)
    acentos = len(re.findall(r"[àâçéèêëîïôûùüÿñãõáíóúì]", titulo.lower()))
    return (en == 0 and (outras >= 2 or (outras >= 1 and acentos >= 1) or acentos >= 3)) or \
        (outras >= 3 and outras > 2 * en)


def modalidades(texto):
    return {g for g, r in GRUPOS_MODALIDADE.items() if r.search(texto)}


def multimodal_forte(texto):
    """Pelo menos duas modalidades de natureza diferente, ou MLLM/VLM explícito."""
    if MM_MODELO.search(texto):
        return True
    grupos = modalidades(texto)
    nao_texto = grupos - {"texto"}
    if len(nao_texto) >= 2:
        return True
    if nao_texto and ("texto" in grupos or LLM_ESTRITO.search(texto)):
        return True
    return bool(MM_PALAVRA.search(texto)) and bool(nao_texto)


def multimodal_fraco(texto):
    return bool(MM_PALAVRA.search(texto)) or bool(modalidades(texto) - {"texto"})


# =====================================================================================
# EXTRAÇÃO DOS SINAIS
# =====================================================================================
def extrair(titulo, resumo, idioma=""):
    t = normalizar(titulo)
    a = normalizar(resumo)
    ta = f"{t}. {a}"
    s = {"t": t, "a": a, "ta": ta, "tem_resumo": len(a) >= MIN_RESUMO}

    idioma = (idioma or "").strip().lower()
    s["n0"] = (not t) or bool(NAO_ARTIGO.search(t)) or nao_ingles(t) or \
        bool(idioma and not idioma.startswith("en"))

    s["mm_forte"] = multimodal_forte(ta)
    s["mm_fraco"] = multimodal_fraco(ta)
    s["mm_titulo"] = bool(MM_MODELO.search(t) or MM_PALAVRA.search(t))
    s["llm"] = bool(LLM_AMPLO.search(ta))
    s["llm_estrito"] = bool(LLM_ESTRITO.search(ta))
    s["llm_titulo"] = bool(LLM_ESTRITO.search(t))
    s["mm_nao_comp"] = bool(MM_NAO_COMPUTACIONAL.search(ta)) and not (
        MM_MODELO.search(ta) or s["llm_estrito"] or COMPUTACIONAL.search(ta))

    t_sem_ag = AGENTE_NAO_COMPUTACIONAL.sub(" ", t)
    a_sem_ag = AGENTE_NAO_COMPUTACIONAL.sub(" ", a)
    s["agente_titulo"] = bool(AGENTE.search(t_sem_ag))
    s["agente_n"] = len(AGENTE.findall(a_sem_ag))
    s["agente_nao_llm_titulo"] = bool(AGENTE_NAO_LLM.search(t))
    s["padrao_titulo"] = bool(PADRAO_TITULO.search(t))
    s["cognitivo_titulo"] = bool(COGNITIVO.search(t))

    t_rev = FALSA_REVISAO.sub(" ", t)
    a_rev = FALSA_REVISAO.sub(" ", a)
    s["rev_forte_titulo"] = bool(REVISAO_FORTE_TITULO.search(t_rev))
    s["rev_fraca_titulo"] = bool(REVISAO_FRACA_TITULO.search(t_rev))
    s["rev_resumo"] = bool(REVISAO_RESUMO.search(a_rev))
    s["sintese_padroes"] = bool(SINTESE_PADROES.search(a)) and (s["padrao_titulo"] or bool(
        re.search(r"\b(patterns?|paradigms?|architectures?)\b", t, re.I)))
    s["org_a"] = bool(ORGANIZACAO_A.search(a))
    s["metodo_a"] = bool(METODO_A.search(a))
    s["dominio_titulo"] = bool(DOMINIO.search(t))
    s["tema_arq_titulo"] = bool(TEMA_ARQUITETURAL_TITULO.search(t))
    s["dominio_n"] = len(distintos(DOMINIO, a))

    # declaração de framework/sistema
    s["decl_fw"], s["decl_fw_tecnica"], s["decl_ev"], s["decl_obj"] = False, False, "", ""
    for regex, texto in ((DECLARA_FRAMEWORK, a), (DECLARA_FRAMEWORK_PASSIVA, a), (DECLARA_FRAMEWORK_APOSTO, a)):
        for m in regex.finditer(texto):
            meio = m.group("meio") or ""
            ultimas = " ".join(meio.split()[-5:])
            if OBJETO_RUIM.search(ultimas):
                continue
            if FRAMEWORK_DE_TECNICA.search(ultimas):
                s["decl_fw_tecnica"] = True
                continue
            s["decl_fw"] = True
            s["decl_ev"] = trecho(regex, texto[m.start():], 90)
            s["decl_obj"] = m.group("obj").lower()
            break
        if s["decl_fw"]:
            break
    s["decl_modelo"] = bool(DECLARA_MODELO.search(a))
    s["fw_titulo"] = bool(FRAMEWORK_TITULO.search(t))
    s["tecnica_fw_titulo"] = bool(re.search(FRAMEWORK_DE_TECNICA.pattern + r"\s+(\w+\s+)?framework", t, re.I))
    s["propoe_sistema"] = s["decl_fw"] or (s["fw_titulo"] and bool(re.search(r"\b" + VERBO_PROPOR, a, re.I)))

    # alteração 1: LLM/MLLM orquestrador de >= 2 ferramentas/modelos, com fluxo (B, alternativa b)
    frase_ctrl = frase_controlador(a)
    s["orquestrador"] = bool(frase_ctrl) and bool(FERRAMENTAS_INVOCADAS.search(a)) and \
        bool(EXECUCAO.search(a)) and bool(PROPOSTA.search(a))
    s["orquestrador_ev"] = trecho(FERRAMENTAS_INVOCADAS, a)
    if s["orquestrador"]:
        # o resumo propõe um sistema (NIC1 só se aplica quando NÃO propõe framework ou sistema)
        s["propoe_sistema"] = True

    # alteração 4: sinais de treino/rede e de sistema sem treino
    s["treino_rede"] = bool(SINAL_TREINO_REDE.search(SEM_TREINO.sub(" ", a)))
    s["sem_treino"] = bool(SEM_TREINO.search(ta))
    # alteração 5: etapas de execução ou resultados descritos
    s["execucao_ou_resultado"] = bool(EXECUCAO_OU_RESULTADO.search(a))

    # componentes e organização
    nomeados = distintos(COMPONENTE_NOMEADO, a)
    genericos = distintos(COMPONENTE_GENERICO, a)
    n_comp = len(nomeados) + (1 if genericos else 0)
    if VARIOS_COMPONENTES.search(a):
        n_comp = max(n_comp, 2)
    s["componentes_n"] = n_comp
    s["componentes_ev"] = ", ".join(sorted(nomeados | genericos)[:4])
    s["termo_arq"] = bool(TERMO_ARQUITETURA.search(a))
    s["fluxo"] = bool(FLUXO.search(a))
    s["entrada"] = bool(ENTRADA.search(a))
    s["fusao"] = bool(FUSAO.search(a))
    s["saida"] = bool(SAIDA.search(a))
    s["engenharia"] = bool(ENGENHARIA.search(ta))
    s["arquitetura_n"] = len(re.findall(r"\b(architectur\w*|platform|toolkit|infrastructure|middleware|pipeline|"
                                        r"workflow|modular|software)\b", a, re.I))

    s["validacao"] = [k for k, r in VALIDACAO.items() if r.search(a)]
    s["tecnica"] = [k for k, r in TECNICA_ML.items() if r.search(a)]
    s["tecnica_titulo"] = bool(TECNICA_TITULO.search(t))

    s["rag_verdade"] = bool(RAG_DE_VERDADE.search(ta))
    s["rag_titulo"] = bool(RAG_DE_VERDADE.search(t) or re.search(r"\bretriev\w*", t, re.I))
    s["rag_n"] = len(MENCAO_RECUPERACAO.findall(a))
    s["tarefa_recuperacao"] = bool(TAREFA_RECUPERACAO.search(ta))
    s["saida_texto"] = bool(SAIDA_TEXTO.search(a))
    s["comp_rag_n"] = len(distintos(COMPONENTE_RAG, a))
    s["nao_texto"] = bool(modalidades(ta) - {"texto"}) or bool(MM_MODELO.search(ta)) or \
        bool(MM_PALAVRA.search(ta))

    s["dataset_principal"] = bool(DATASET_PRINCIPAL.search(a)) or bool(DATASET_TITULO.search(t))
    s["avaliacao"] = bool(AVALIACAO_TITULO.search(t)) or bool(AVALIACAO_RESUMO.search(a))
    s["seguranca"] = bool(SEGURANCA.search(t)) or len(distintos(SEGURANCA, a)) >= NIC1_MIN_ABS
    s["estreita"] = bool(TECNICA_ESTREITA.search(t)) or len(distintos(TECNICA_ESTREITA, a)) >= NIC1_MIN_ABS
    s["conceitual"] = bool(CONCEITUAL.search(a))

    # ---- arquitetura de SISTEMA × arquitetura de MODELO (no título e no resumo)
    t_ag = AGENTE_NAO_COMPUTACIONAL.sub(" ", ta)
    sistema = distintos(COMPONENTE_SISTEMA, ta) | distintos(COMPONENTE_AGENTE, t_ag)
    agente_llm = (s["agente_titulo"] or s["agente_n"] >= 1) and s["llm_estrito"] and \
        not (s["agente_nao_llm_titulo"] and not s["llm_titulo"])
    if agente_llm and not any("agent" in c for c in sistema):
        sistema.add("agent")
    if s["rag_verdade"]:
        sistema.add("retrieval (RAG)")
    encoders = distintos(ENCODER_MODALIDADE, ta)
    if sistema:
        sistema |= encoders
    modelo = distintos(COMPONENTE_MODELO, SEM_TREINO.sub(" ", ta))
    if sistema:
        modelo -= {e.split()[-1].rstrip("s") for e in encoders}
    s["sistema"], s["modelo"] = sistema, modelo
    s["sistema_n"] = len(sistema)
    s["sistema_ev"] = ", ".join(sorted(sistema)[:4])
    s["modelo_ev"] = ", ".join(sorted(modelo)[:4])
    s["ambiguo"] = bool(COMPONENTE_AMBIGUO.search(ta)) or bool(VARIOS_COMPONENTES.search(ta))
    s["estilo"] = bool(ESTILO_ARQUITETURAL.search(ta))
    s["agente_llm"] = agente_llm
    # o LLM/MLLM orquestra ferramentas ou modelos (B: "orquestração"); o prompt não exige
    # palavras de execução nem verbo de proposta
    s["orq"] = bool(frase_controlador(a)) and bool(FERRAMENTAS_INVOCADAS.search(a))
    # interações: verbo de interação numa frase (do título ou do resumo) que cita componente de sistema
    s["interacao"], s["interacao_ev"] = False, ""
    if sistema:
        comp_frase = [COMPONENTE_SISTEMA, COMPONENTE_AGENTE] + ([ENCODER_MODALIDADE] if encoders else []) + \
            ([rx(r"\bagents?\b")] if agente_llm else []) + ([RAG_DE_VERDADE] if s["rag_verdade"] else [])
        for frase in re.split(r"(?<=[.!?;])\s+", t_ag):
            if any(r.search(frase) for r in comp_frase) and INTERACAO.search(frase):
                s["interacao"], s["interacao_ev"] = True, trecho(INTERACAO, frase, 40)
                break
    # IC8: componentes com responsabilidades distintas (>= 2 componentes de sistema diferentes) E as
    # interações entre eles; ou LLM/MLLM que orquestra (invoca) ferramentas/modelos
    s["ic8"] = (s["sistema_n"] >= 2 and s["interacao"]) or s["orq"]
    s["fw_avaliacao"] = bool(FW_AVALIACAO.search(ta))
    # contribuição restrita à arquitetura de MODELO: só componentes internos da rede
    s["so_modelo"] = s["sistema_n"] == 0 and not s["orq"] and bool(modelo)
    return s


# =====================================================================================
# DECISÃO (prompt-criterioso.md)
# =====================================================================================
def ics(s, extras=()):
    lista = ["IC4", "IC5"]
    if s["mm_forte"]:
        lista.append("IC7")
    if s["engenharia"] or s["estilo"]:
        lista.append("IC2")
    if s["ic8"]:
        lista.append("IC8")
    if s["ic10"]:
        lista.append("IC10")
    if s["ic11"]:
        lista.append("IC11")
    lista += list(extras)
    ordem = ["IC1", "IC2", "IC3", "IC4", "IC5", "IC7", "IC8", "IC9", "IC10", "IC11"]
    return [x for x in ordem if x in set(lista)]


def resultado(cls, code, ic, ec, just):
    return {"classification": cls, "code": code, "ic": ic, "ec": ec, "justificativa": just}


def estudo_secundario(s):
    """(candidato, evidência): survey/review/taxonomia/SoK/roadmap ou síntese de padrões."""
    candidato = s["rev_forte_titulo"] or s["rev_resumo"] or s["sintese_padroes"]
    if not candidato or (s["avaliacao"] and not s["rev_resumo"] and not s["rev_forte_titulo"]):
        return False, ""
    ev = trecho(REVISAO_FORTE_TITULO, FALSA_REVISAO.sub(" ", s["t"])) or trecho(REVISAO_RESUMO, s["a"]) or \
        trecho(SINTESE_PADROES, s["a"])
    return True, ev


def nucleo_ev(s):
    if s["agente_llm"]:
        return f"agentes LLM/MLLM ({trecho(AGENTE, AGENTE_NAO_COMPUTACIONAL.sub(' ', s['ta']))})"
    if s["orq"]:
        return f"LLM que orquestra {trecho(FERRAMENTAS_INVOCADAS, s['a'])}"
    return f"pipeline RAG ({trecho(RAG_DE_VERDADE, s['ta'])})"


def sinais_ec1(s):
    """Motivo de EC1 (modelo de ML puro / procedimento de treino / arquitetura de modelo), ou ""."""
    modelo_treinado = s["decl_modelo"] and not s["decl_fw"] and s["treino_rede"] and not s["sem_treino"]
    treino_domina = len(s["tecnica"]) > MAX_TECNICA and not s["decl_fw"]
    fw_de_treino = (s["decl_fw_tecnica"] or s["tecnica_fw_titulo"]) and not s["decl_fw"]
    if s["ic8"]:
        return "o “framework” é um procedimento de treino" if fw_de_treino and not s["fw_avaliacao"] else ""
    if s["so_modelo"]:
        return (f"só arquitetura de modelo ({s['modelo_ev']}), sem componentes de sistema"
                + (", mesmo declarada como framework/sistema/arquitetura" if s["propoe_sistema"] else ""))
    if fw_de_treino:
        return ("o “framework” é um procedimento de avaliação, sem arquitetura de sistema descrita"
                if s["fw_avaliacao"] else "o “framework” é um procedimento de treino")
    if treino_domina and not s["sistema_n"]:
        return f"vocabulário de treino domina o resumo ({', '.join(s['tecnica'][:5])})"
    if modelo_treinado and not s["sistema_n"]:
        return f"apresentado como rede/modelo/método com treino/rede ({trecho(DECLARA_MODELO, s['a'], 70)})"
    return ""


def tema_secundario(s):
    return s["mm_forte"] or s["mm_titulo"] or s["llm_titulo"] or s["agente_titulo"] or \
        s["cognitivo_titulo"] or s["padrao_titulo"] or s["llm_estrito"]


def revisao_de_dominio(s):
    return s["dominio_titulo"] and not (s["tema_arq_titulo"] or s["padrao_titulo"] or s["mm_titulo"] or
                                        s["llm_titulo"] or s["agente_titulo"])


def avaliar_criterios(s):
    """Cada critério do protocolo com "yes", "no" ou "?" ("?" = o título e o resumo não permitem decidir).
    Nos critérios de exclusão (EC, NIC, N0), "yes" significa que o motivo de exclusão se aplica."""
    yn = lambda v: "yes" if v else "no"
    c = {}
    cand_a, _ = estudo_secundario(s)
    sec_tema = cand_a and tema_secundario(s) and not revisao_de_dominio(s)
    livro = bool(LIVRO.search(s["ta"]))
    nao_artigo = (not s["t"]) or bool(NAO_ARTIGO.search(s["t"])) or livro
    sem_llm_agente = not (s["llm_estrito"] or s["agente_n"] or s["agente_titulo"])

    # inclusão
    if s["mm_nao_comp"] or not s["mm_fraco"]:
        c["IC7"] = "no"
    else:
        c["IC7"] = "yes" if s["mm_forte"] else "?"
    if s["ic8"]:
        c["IC8"] = "yes"
    else:
        c["IC8"] = "no" if (s["sistema_n"] == 0 and not s["ambiguo"]) else "?"
    if s["ic10"]:
        c["IC10"] = "yes"
    else:
        c["IC10"] = "no" if (s["ic8"] or sem_llm_agente) else "?"
    if s["ic11"]:
        c["IC11"] = "yes"
    else:
        c["IC11"] = "no" if (cand_a or (s["ic8"] and s["ic10"]) or s["avaliacao"]) else "?"
    if (s["ic8"] and s["mm_forte"]) or (sec_tema and s["org_a"]):
        c["IC1"] = "yes"
    elif c["IC7"] == "no" or s["so_modelo"] or (not cand_a and s["sistema_n"] == 0 and not s["ambiguo"]):
        c["IC1"] = "no"
    else:
        c["IC1"] = "?"
    c["IC2"] = yn(s["engenharia"] or s["estilo"])
    c["IC3"] = yn(sec_tema)
    c["IC4"] = yn(not nao_artigo)
    c["IC5"] = yn(s["ingles"])
    if s["rag_verdade"] and s["nao_texto"] and s["saida_texto"]:
        c["IC9"] = "yes"
    else:
        c["IC9"] = "no" if (not s["rag_verdade"] and s["rag_n"] == 0) else "?"

    # exclusão
    c["N0"] = yn(s["n0"] or livro)
    c["NIC7"] = {"yes": "no", "no": "yes", "?": "?"}[c["IC7"]]
    c["NIC10"] = {"yes": "no", "no": "yes", "?": "?"}[c["IC10"]]
    c["NIC8"] = yn(s["propoe_sistema"] and not s["ic8"] and s["sistema_n"] == 0 and not s["modelo"] and not s["ambiguo"] and
                   not s["fluxo"] and not cand_a)
    if sec_tema:
        c["NIC1"] = "no"
    else:
        c["NIC1"] = yn((cand_a and not revisao_de_dominio(s)) or s["seguranca"] or
                       (s["dataset_principal"] and not (s["propoe_sistema"] and s["ic8"] and s["ic10"])) or
                       (s["estreita"] and not (s["ic8"] and s["ic10"] and s["ic11"])) or
                       (s["avaliacao"] and not s["ic11"]))
    if cand_a:
        c["EC1"] = "no"
    elif sinais_ec1(s):
        c["EC1"] = "yes"
    else:
        c["EC1"] = "?" if (not s["ic8"] and s["sistema_n"] == 0 and s["ambiguo"]) else "no"
    c["EC2"] = yn((cand_a and revisao_de_dominio(s)) or
                  (not cand_a and s["ic8"] and s["ic10"] and not s["ic11"]) or
                  (not cand_a and s["dominio_titulo"] and s["dominio_n"] >= 2 and not s["ic11"] and
                   not s["sistema_n"] and not s["ambiguo"]))
    c["EC5"] = yn(s["conceitual"] and not s["validacao"] and not s["execucao_ou_resultado"] and not cand_a)
    return {k: c[k] for k in CRITERIOS}


def classificar(titulo, resumo, idioma=""):
    s = extrair(titulo, resumo, idioma)
    idioma = (idioma or "").strip().lower()
    s["ingles"] = bool(s["t"]) and not nao_ingles(s["t"]) and not (idioma and not idioma.startswith("en"))
    # IC10 (núcleo): LLM/MLLM como agente ou orquestrador, ou pipeline RAG
    s["ic10"] = s["agente_llm"] or s["orq"] or s["rag_verdade"]
    # IC11 (proposta própria): o artigo propõe/apresenta o seu próprio sistema
    s["ic11"] = s["propoe_sistema"] or s["orq"] or bool(PROPOSTA_PROPRIA.search(s["a"])) or s["agente_titulo"]
    r = decidir(s)
    r["criterios"] = avaliar_criterios(s)
    if not s["tem_resumo"] and r["classification"] == "maybe":
        # resumo ausente/truncado e sem exclusão clara pelo título: o título sozinho não permite decidir
        # os critérios ("?"), exceto N0, IC4, IC5 e o que o título já mostra como cumprido
        for k, v in r["criterios"].items():
            if k not in ("N0", "IC4", "IC5") and v == ("no" if k.startswith("IC") else "yes"):
                r["criterios"][k] = "?"
    # IC atendidos e EC aplicados saem da avaliação de cada critério
    r["ic"] = [k for k, v in r["criterios"].items() if k.startswith("IC") and v == "yes"]
    r["ec"] = [k for k, v in r["criterios"].items() if k.startswith("EC") and v == "yes"]
    return r


def decidir(s):

    # 1. N0 (inclui livro ou capítulo de livro)
    if s["n0"]:
        return resultado("no", "N0", [], [], "Registro sem título, que não é artigo (anais, editorial, errata, "
                                              "retratação) ou que não está em inglês.")
    if LIVRO.search(s["ta"]):
        return resultado("no", "N0", [], [], f"Livro ou capítulo de livro ({trecho(LIVRO, s['ta'])}), não artigo.")

    # 2. NIC7: "multimodal" não computacional, ou nada de multimodal, LLM ou agentes
    if s["mm_nao_comp"]:
        return resultado("no", "NIC7", ["IC5"], [], f"“Multimodal” em sentido não computacional "
                                                    f"({trecho(MM_NAO_COMPUTACIONAL, s['ta'])}).")
    if not (s["mm_fraco"] or s["llm"] or s["agente_titulo"] or s["agente_n"]):
        return resultado("no", "NIC7", ["IC5"], [], "Título e resumo não trazem dados/modelos multimodais, "
                                                    "LLM nem agentes.")

    # 3. resumo ausente: decide pelo título; sem exclusão clara, maybe
    if not s["tem_resumo"]:
        return resultado("maybe", "M", ics(s), [], "Resumo ausente ou truncado: decidido pelo título, que "
                                                   "não traz motivo claro de exclusão.")

    # 4. estudo secundário: nunca "yes"; maybe se o tema é multimodal/agentes/LLM/paradigmas, senão "no"
    cand_a, ev_a = estudo_secundario(s)
    if cand_a:
        tema_a = tema_secundario(s)
        if revisao_de_dominio(s):
            return resultado("no", "EC2", ics(s, ["IC3"]), ["EC2"],
                             f"Estudo secundário: revisão de um domínio de aplicação ({trecho(DOMINIO, s['t'])}), "
                             f"com a IA como ferramenta, sem foco arquitetural.")
        if not tema_a:
            return resultado("no", "NIC1", ics(s, ["IC3"]), [],
                             f"Estudo secundário {ev_a} fora dos temas da revisão (multimodal, agentes, LLM, "
                             f"paradigmas cognitivos).")
        return resultado("maybe", "M", ics(s, ["IC3"]), [],
                         f"Estudo secundário: {ev_a} sobre multimodal, agentes, LLM ou paradigmas; tratado à parte "
                         f"(nunca “yes” nesta versão).")

    # 5. NIC7 (IC7 vale para todos os arquétipos): sistema só de texto, sem nenhum sinal multimodal
    if not s["mm_fraco"]:
        return resultado("no", "NIC7", ["IC5"], [], "Não usa duas ou mais modalidades: LLM/agentes/RAG só com "
                                                    "texto (IC7).")

    # 6. NIC1
    sistema_completo = s["ic8"] and s["ic10"] and s["ic11"]
    if s["seguranca"]:
        return resultado("no", "NIC1", ics(s), [], f"Foco em segurança/robustez/ataque "
                                                   f"({trecho(SEGURANCA, s['ta'])}).")
    if s["dataset_principal"] and not (s["propoe_sistema"] and s["ic8"] and s["ic10"]):
        return resultado("no", "NIC1", ics(s), [], f"O foco principal é o benchmark/dataset "
                                                   f"({trecho(DATASET_TITULO, s['t']) or trecho(DATASET_PRINCIPAL, s['a'])}), "
                                                   f"sem sistema próprio com IC8 e IC10.")
    if s["estreita"] and not sistema_completo:
        return resultado("no", "NIC1", ics(s), [], f"Técnica estreita ({trecho(TECNICA_ESTREITA, s['ta'])}), "
                                                   f"sem sistema próprio.")
    if s["avaliacao"] and not s["ic11"]:
        return resultado("no", "NIC1", ics(s), [], "Avalia ou compara modelos existentes, sem propor sistema.")

    # 7. NIC10: sistema com organização descrita, mas sem LLM/MLLM como agente/orquestrador e sem RAG
    if not s["ic10"] and (s["ic8"] or not (s["llm_estrito"] or s["agente_n"] or s["agente_titulo"])):
        return resultado("no", "NIC10", ics(s), [],
                         "O núcleo do sistema não é LLM/MLLM como agente/orquestrador nem pipeline RAG (IC10)"
                         + (f"; componentes: {s['sistema_ev']}." if s["sistema_ev"] else "."))

    # 8. EC5: proposta só conceitual
    if s["conceitual"] and not s["validacao"] and not s["execucao_ou_resultado"]:
        return resultado("no", "EC5", ics(s), ["EC5"], f"Proposta só conceitual ({trecho(CONCEITUAL, s['a'])}), "
                                                       f"sem implementação nem validação.")

    fw_de_treino = (s["decl_fw_tecnica"] or s["tecnica_fw_titulo"]) and not s["decl_fw"]

    # 9. yes: estudo primário com IC7 (duas ou mais modalidades), IC8, IC10 e IC11, sem EC1/EC2/EC5
    if s["mm_forte"] and s["ic8"] and s["ic10"] and s["ic11"] and not (fw_de_treino and not s["fw_avaliacao"]):
        nucleo = nucleo_ev(s)
        # B: agentes LLM/MLLM ou LLM que orquestra ferramentas/modelos
        if s["agente_llm"] or s["orq"]:
            return resultado("yes", "B", ics(s, ["IC1"]), [],
                             f"Sistema multimodal baseado em {nucleo}, com componentes de sistema "
                             f"({s['sistema_ev']}) que interagem.")
        # C: framework/plataforma/pipeline/arquitetura de sistema declarado, ou engenharia
        declarado = s["decl_fw"] or s["fw_titulo"] or s["fw_avaliacao"] or s["engenharia"] or s["estilo"]
        if declarado:
            return resultado("yes", "C", ics(s, ["IC1"]), [],
                             f"Framework/sistema multimodal declarado: {s['decl_ev'] or trecho(FRAMEWORK_TITULO, s['t']) or 'sistema'}, "
                             f"com núcleo em {nucleo} e componentes de sistema ({s['sistema_ev']}).")
        # D: RAG com entrada não textual e saída em texto
        if s["rag_verdade"] and s["nao_texto"] and s["saida_texto"]:
            return resultado("yes", "D", ics(s, ["IC1", "IC9"]), [],
                             f"RAG com entrada não textual e saída em texto ({trecho(RAG_DE_VERDADE, s['ta'])}), "
                             f"com componentes de sistema ({s['sistema_ev']}).")
        # demais sistemas multimodais com núcleo IC10 e organização descrita: C
        return resultado("yes", "C", ics(s, ["IC1"]), [],
                         f"Sistema multimodal com núcleo em {nucleo} e componentes de sistema ({s['sistema_ev']}) "
                         f"que interagem ({s['interacao_ev']}).")

    # 10. Exclusões EC1, EC2, NIC8
    motivo = sinais_ec1(s)
    if motivo:
        return resultado("no", "EC1", ics(s), ["EC1"], f"Modelo de ML sem contribuição de sistema: {motivo}.")

    if s["ic8"] and s["ic10"] and not s["ic11"]:
        return resultado("no", "EC2", ics(s), ["EC2"], f"Usa {nucleo_ev(s)} existente como ferramenta, sem propor "
                                                       f"sistema próprio (IC11).")
    if s["dominio_titulo"] and s["dominio_n"] >= 2 and not s["ic11"] and not s["sistema_n"] and not s["ambiguo"]:
        return resultado("no", "EC2", ics(s), ["EC2"], f"Foco na aplicação de domínio "
                                                       f"({trecho(DOMINIO, s['t'])}), sem insight arquitetural.")

    if s["propoe_sistema"] and s["sistema_n"] == 0 and not s["modelo"] and not s["ambiguo"] and not s["fluxo"]:
        return resultado("no", "NIC8", ics(s), [], "Propõe framework/sistema, mas o título e o resumo não citam "
                                                   "nenhum componente nem organização do sistema.")

    # 11. maybe: qual critério obrigatório não pôde ser decidido
    extras = ["IC9"] if s["rag_verdade"] and s["nao_texto"] else []
    if s["ic8"] and s["ic10"] and not s["mm_forte"]:
        return resultado("maybe", "M", ics(s, extras), [],
                         f"Sistema com núcleo em {nucleo_ev(s)} e organização descrita, mas não fica claro se "
                         "integra duas ou mais modalidades (IC7).")
    if not s["ic10"]:
        return resultado("maybe", "M", ics(s, extras), [],
                         "Cita LLM/agentes, mas não dá para saber se o LLM atua como agente/orquestrador ou se há "
                         "RAG (IC10), nem ver a organização do sistema (IC8).")
    if s["sistema_n"] == 0 and s["ambiguo"]:
        return resultado("maybe", "M", ics(s, extras), [],
                         "Cita módulos/componentes, mas não dá para saber se são do sistema ou internos da rede "
                         "(IC8/EC1 indecidíveis).")
    if s["sistema_n"] >= 2:
        return resultado("maybe", "M", ics(s, extras), [],
                         f"Nomeia componentes de sistema ({s['sistema_ev']}), mas não descreve as interações entre "
                         "eles (IC8 indecidível nesta etapa; podem estar no texto completo ou em diagrama).")
    if s["sistema_n"] == 1:
        return resultado("maybe", "M", ics(s, extras), [],
                         f"Cita um só componente de sistema ({s['sistema_ev']}): não dá para ver componentes com "
                         "responsabilidades distintas e suas interações (IC8 indecidível).")
    return resultado("maybe", "M", ics(s, extras), [],
                     "Não dá para decidir pelo título e resumo se há arquitetura de sistema (IC8) nem motivo "
                     "claro de exclusão.")


def criterios_decisivos(cls, code, ic, ec):
    if not cls:
        return ""
    desc = DESCRICAO.get(code, "")
    if cls == "yes":
        partes = [f"INCLUÍDO pelo arquétipo {code}: {desc}"]
    elif cls == "no":
        partes = [f"EXCLUÍDO por {code}: {desc}"]
    else:
        partes = [f"INDECISO: {desc}"]
    if ic:
        partes.append("IC atendidos: " + ", ".join(ic))
    if ec:
        partes.append("EC aplicados: " + ", ".join(ec))
    return ". ".join(partes)


# =====================================================================================
# PLANILHA
# =====================================================================================
def ler_planilha(caminho):
    if not os.path.isfile(caminho):
        sys.exit(f"Planilha não encontrada: '{caminho}' (pasta atual: {os.getcwd()})")
    csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        cabecalho = f.readline()
        try:
            sep = csv.Sniffer().sniff(cabecalho, delimiters=",;\t").delimiter
        except csv.Error:
            sep = ","
        f.seek(0)
        if f.read(1) != "﻿":
            f.seek(0)
        linhas = list(csv.reader(f, delimiter=sep))
    if not linhas:
        sys.exit("Planilha vazia.")
    return sep, [c.strip() for c in linhas[0]], linhas[1:]


def achar_coluna(colunas, nome):
    for i, c in enumerate(colunas):
        if c.lower() == nome.lower():
            return i
    return None


def main():
    ap = argparse.ArgumentParser(description="Triagem por título + resumo (prompt-criterioso.md), "
                                             "determinística, sem Claude.")
    ap.add_argument("entrada", nargs="?", help="planilha CSV")
    ap.add_argument("-o", "--saida", help="CSV de saída (padrão: <entrada>_triagem_criterioso.csv)")
    ap.add_argument("--filtro", default="",
                    help="se informado (ex.: yes,maybe), avalia só as linhas com esses valores na coluna de "
                         "classificação do título; padrão: avalia todas")
    ap.add_argument("--coluna-classificacao", default="classification")
    ap.add_argument("--coluna-titulo", default="title")
    ap.add_argument("--coluna-resumo", default="abstract")
    ap.add_argument("--coluna-key", default="key")
    ap.add_argument("--coluna-idioma", default="language")
    ap.add_argument("--amostra", type=int, metavar="N", help="avalia só os N primeiros artigos elegíveis")
    ap.add_argument("--so-avaliados", action="store_true", help="grava só as linhas avaliadas")
    ap.add_argument("--simular", action="store_true", help="só mostra as contagens, sem classificar nem gravar")
    ap.add_argument("--titulo", help="testa um único artigo (com --resumo)")
    ap.add_argument("--resumo", default="")
    args = ap.parse_args()

    if args.titulo is not None:
        r = classificar(args.titulo, args.resumo)
        print(f"{r['classification']} | {r['code']} | IC: {';'.join(r['ic'])} | EC: {';'.join(r['ec'])}\n"
              f"{r['justificativa']}\n" + " ".join(f"{k}={v}" for k, v in r["criterios"].items()))
        return
    if not args.entrada:
        ap.error("informe a planilha de entrada (ou --titulo para testar um artigo)")

    inicio = time.time()
    sep, colunas, linhas = ler_planilha(args.entrada)
    i_tit = achar_coluna(colunas, args.coluna_titulo)
    i_res = achar_coluna(colunas, args.coluna_resumo)
    i_cls = achar_coluna(colunas, args.coluna_classificacao)
    i_key = achar_coluna(colunas, args.coluna_key)
    i_idi = achar_coluna(colunas, args.coluna_idioma)
    if i_tit is None or i_res is None:
        sys.exit(f"Colunas de título/resumo não encontradas ('{args.coluna_titulo}', '{args.coluna_resumo}').")
    filtro = {x.strip().lower() for x in args.filtro.split(",") if x.strip()}
    if not filtro:
        i_cls = None  # o prompt-criterioso.md avalia todas as linhas

    def campo(linha, i):
        return linha[i] if i is not None and i < len(linha) else ""

    # seleção e duplicatas (EC3)
    primeira, selecionados, duplicata = {}, [], {}
    for n, linha in enumerate(linhas):
        if not any(c.strip() for c in linha):
            continue
        titulo = campo(linha, i_tit)
        chave = re.sub(r"[^a-z0-9]", "", titulo.lower())
        if chave and chave in primeira:
            duplicata[n] = primeira[chave]
        elif chave:
            primeira[chave] = campo(linha, i_key) or f"linha {n + 2}"
        if i_cls is None or campo(linha, i_cls).strip().lower() in filtro:
            selecionados.append(n)
    avaliar = [n for n in selecionados if n not in duplicata]
    if args.amostra:
        avaliar = avaliar[:args.amostra]
    print(f"Linhas: {len(linhas)} | selecionadas: {len(selecionados)} | duplicatas: "
          f"{sum(n in duplicata for n in selecionados)} | a classificar: {len(avaliar)}", file=sys.stderr)
    if args.simular:
        return

    respostas = {n: classificar(campo(linhas[n], i_tit), campo(linhas[n], i_res), campo(linhas[n], i_idi))
                 for n in avaliar}

    saida = args.saida or os.path.splitext(args.entrada)[0] + "_triagem_criterioso.csv"
    sel, aval = set(selecionados), set(avaliar)
    contagem = Counter()
    with open(saida, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=sep, lineterminator="\n")
        w.writerow(colunas + COLUNAS_NOVAS + CRITERIOS)
        for n, linha in enumerate(linhas):
            if args.so_avaliados and n not in aval:
                continue
            linha = linha + [""] * (len(colunas) - len(linha))
            dup = duplicata.get(n, "")
            if n in respostas:
                r = respostas[n]
                vals = [r["classification"], r["code"], ";".join(r["ic"]), ";".join(r["ec"]),
                        r["justificativa"], r["classification"]]
                crit = criterios_decisivos(r["classification"], r["code"], r["ic"], r["ec"])
                cols_crit = [r["criterios"][k] for k in CRITERIOS]
            elif n in sel and dup:
                vals = ["no", "EC3", "", "EC3", f"Duplicata de {dup}.", "no"]
                crit = criterios_decisivos("no", "EC3", [], ["EC3"])
            elif n in sel:
                vals, crit = [""] * 6, ""  # fora da amostra
            else:
                vals, crit = ["", "", "", "", "", "no" if i_cls is not None else ""], ""
            if n in sel and vals[0]:
                contagem[(vals[0], vals[1])] += 1
            w.writerow(linha + [dup] + vals + [crit] + (cols_crit if n in respostas else [""] * len(CRITERIOS)))

    print("\nResultado:", file=sys.stderr)
    for cls in ("yes", "maybe", "no"):
        cods = sorted(((c, q) for (k, c), q in contagem.items() if k == cls), key=lambda x: -x[1])
        if cods:
            print(f"  {cls:<5} {sum(q for _, q in cods):>6}   " + " · ".join(f"{c} {q}" for c, q in cods),
                  file=sys.stderr)
    print(f"Saída gravada em: {saida} ({time.time() - inicio:.0f} s)", file=sys.stderr)


if __name__ == "__main__":
    main()
