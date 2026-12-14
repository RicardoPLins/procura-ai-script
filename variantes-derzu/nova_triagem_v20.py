#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
nova_triagem_v20.py: VARIANTE MAIS ABRANGENTE do nova_triagem.py (gerada a partir dele).

O objetivo é classificar como yes todos os artigos de artigos_ouro.csv. As regras são as do
nova_triagem.py (descritas abaixo), com estes afrouxamentos:
    K01  B: palavra de execução do LLM orquestrador ampliada (achieve, process, combination, enable...)
    K02  B/C/D: agentes com papel (director agent, role-specific agents) e modelos especialistas contam como componentes
    K03  validação: novos sinais (demonstração/efetividade, código/demo/URL, estudo de caso/zero-shot/tarefas)
    K06  C/E: organização de ponta a ponta = (componente OU fluxo OU processamento) e (entrada OU saída)
    K07  C/E: “approach/method” vale como declaração quando não há rede/perda/treino
    K08  B: mínimo de componentes 2 -> 1
    K09  D: menções a recuperação 4 -> 3 e validação 2 -> 1
    K10  B: LLM orquestrador sem exigir palavra de execução nem verbo de proposta
    K11  B: “multi-agent” no título + LLM dispensa a contagem de componentes
    K12  C/E: aceita multimodal fraco ou LLM (não exige multimodal forte)
    K13  EC1/C/E: limite de termos de técnica de ML 3 -> 5
    K14  NIC1: segurança/técnica estreita só com 5+ termos; avaliação não exclui quem cita 2+ componentes
    K15  EC2: não exclui artigos com LLM ou agentes
    K16  B: aceita agente sem “agent” no título se houver 3+ menções no resumo (mínimo com título: 2)
    K17  C/E: mínimo de sinais de validação -> 1
    K20  tolerância: A/B/C/D/E com até 2 requisitos brandos faltando vira yes
    K21  D: menções a recuperação -> 2
Os trechos alterados estão marcados com "(variante)" no código.

Saída padrão: <entrada>_nova_triagem_v20.csv

----- descrição original -----
nova_triagem.py: triagem por TÍTULO + RESUMO em modo RIGOROSO, determinística.

Implementa em Python, só com regras (expressões regulares e contagens), o que o novo-prompt.md
pede ao revisor. Não chama o Claude, não usa API, rede nem login. Dá sempre o mesmo resultado para
a mesma entrada. É autônomo: usa só a biblioteca padrão e não importa nenhum outro script do
projeto.

AS REGRAS SEGUEM O novo-prompt.md, NA MESMA ORDEM
  1. N0    não está em inglês ou não é artigo (anais, editorial, errata, retratação...)
  2. NIC7  "multimodal" não computacional, ou sem dados multimodais, LLM ou agentes
  3. A     estudo secundário: todos os requisitos de evidência do arquétipo A
           (revisão de domínio de aplicação -> EC2; falta de evidência -> maybe)
  4. NIC1  benchmark/dataset, avaliação, segurança ou técnica estreita, só quando o resumo
           NÃO propõe framework/sistema
  5. B, C, D, E  "yes" só se TODOS os requisitos de evidência do arquétipo forem cumpridos,
           na ordem do prompt (A, B, C, D, E)
  6. EC1, EC2, EC5, NIC8  exclusões, nesta ordem
  7. M     tudo o que é plausível e não alcançou "yes" nem tem motivo claro de exclusão
  Inclui as regras do novo-prompt.md revisado:
    - B aceita LLM/MLLM orquestrador (controla/invoca >= 2 ferramentas ou modelos) mesmo sem "agent";
    - termos de arquitetura incluem sistema, paradigma de sistema, controlador, módulos, API/interface;
    - D aceita sistema RAG declarado, com RAG no título e entradas multimodais nomeadas;
    - EC1 por "abordagem/método" só com rede/perda/pesos/treino; sistema sem treino que compõe
      modelos prontos não é EC1;
    - EC5 não se aplica quando o resumo descreve as etapas de execução ou relata resultados.
  Os limites numéricos do prompt (3 menções a agente, 4 menções a recuperação, 2 componentes,
  4 sinais de validação para C/E, 2 para D, mais de 3 termos de técnica de ML -> EC1) estão nas
  constantes do bloco "LIMITES".

ENTRADA
  Planilha CSV com colunas de título e resumo (padrão: title e abstract). Se houver coluna
  "classification" (saída da triagem por título), só as linhas yes/maybe são avaliadas (--filtro).
  Resumo ausente ou curto: decide pelo título; sem exclusão clara, fica "maybe".
  Títulos repetidos são marcados como duplicata (EC3), como no resto do fluxo.

SAÍDA (padrão: <entrada>_nova_triagem.csv; use -o para outro nome)
  Todas as colunas originais e, no fim:
    duplicado_de, abstract_classification, abstract_code, abstract_ic, abstract_ec,
    abstract_justificativa, final_classification, criterios_decisivos

USO
  python3 nova_triagem_v20.py planilha.csv --simular
  python3 nova_triagem_v20.py planilha.csv --amostra 50 --so-avaliados -o amostra.csv
  python3 nova_triagem_v20.py planilha.csv
  python3 nova_triagem_v20.py --titulo "..." --resumo "..."   # testa um artigo
"""
import argparse
import csv
import os
import re
import sys
import time
from collections import Counter

# =====================================================================================
# LIMITES (os números do novo-prompt.md)
# =====================================================================================
MIN_RESUMO = 50          # caracteres; abaixo disso o resumo é considerado ausente
B_MIN_MENCOES_AGENTE = 2  # B: "agente" central no resumo (pelo menos 3 menções)
B_MIN_COMPONENTES = 1     # B: pelo menos 2 componentes distintos
B_MIN_FERRAMENTAS = 2     # B (b): LLM orquestrador invoca pelo menos 2 ferramentas ou modelos
D_MIN_MENCOES_RAG = 2     # D: pelo menos 4 menções a RAG/retrieval
D_MIN_COMPONENTES = 2     # D: pelo menos 2 componentes distintos
D_MIN_VALIDACAO = 1       # D: pelo menos 2 sinais de validação
CE_MIN_VALIDACAO = 1      # C/E: pelo menos 4 sinais de validação
CE_MAX_TECNICA = 5        # C/E: mais de 3 termos distintos de técnica de ML indicam EC1
TOLERANCIA = 2         # (variante) requisitos que podem faltar num arquétipo B/C/D/E e A e ainda dar yes
NIC1_MIN_ABS = 5          # NIC1: termos distintos de segurança/técnica estreita no resumo (sem estar no título)

COLUNAS_NOVAS = ["duplicado_de", "abstract_classification", "abstract_code", "abstract_ic",
                 "abstract_ec", "abstract_justificativa", "final_classification", "criterios_decisivos"]

DESCRICAO = {
    "A": "estudo secundário (survey/review/taxonomia) sobre multimodal, LLM, agentes ou paradigmas cognitivos",
    "B": "sistema de agentes LLM/MLLM ou LLM orquestrador de ferramentas/modelos, com organização descrita",
    "C": "framework/plataforma/pipeline/arquitetura de sistema multimodal ou baseado em LLM",
    "D": "recuperação aumentada (RAG) com entradas não textuais/heterogêneas e saída em texto",
    "E": "framework/sistema multimodal com estrutura descrita (exceção restrita a EC1)",
    "M": "plausível, mas sem a evidência forte exigida para yes e sem motivo claro de exclusão",
    "N0": "não está em inglês ou o registro não é um artigo",
    "NIC7": "não usa dados/modelos multimodais nem LLM/agentes",
    "NIC1": "contribuição não arquitetural (benchmark/dataset, avaliação, segurança ou técnica estreita)",
    "EC1": "modelo de ML puro, sem contribuição arquitetural de sistema",
    "EC2": "foco só na aplicação de domínio, sem insight arquitetural",
    "EC3": "duplicata de outro artigo da planilha",
    "EC5": "proposta só conceitual, sem implementação nem validação",
    "NIC8": "propõe algo, mas sem arquitetura identificável",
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
              r"collaborat\w*|summari[sz]\w* the (response|results?)|intermediate outputs?|achiev\w*|"
              r"synerg\w*|combination|process\w*|accept\w*|associat\w*|perform\w*|solv\w*|"
              r"address\w*|enabl\w*|reason\w* and act\w*|actions?)\b")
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
# (variante) agentes com papel e modelos especialistas contam como componentes distintos
COMPONENTE_AGENTE = rx(r"\b(director|leader|lead|manager|planner|planning|executor|execution|critic|reviewer|"
                       r"coordinator|router|supervisor|master|worker|expert|specialist|role-specific|"
                       r"role-playing|specialized|specialised|vision|visual|perception|reasoning|memory|tool|"
                       r"search|retrieval|verification|verifier|reflection|summari[sz]\w*|diagnostic|analysis|"
                       r"decision|action|evaluation|evaluator|coding|coder|writer|reader|domain|task|"
                       r"orchestrat\w*|central|master|sub)(-| )(llm |mllm |vlm )?agents?\b|"
                       r"\b(specialized|specialised|specialist|expert|vision|visual|off-the-shelf|external|"
                       r"foundation|domain-specific) (vision |visual |ai |foundation )?(models|experts|tools)\b|"
                       r"\bpool of ([\w-]+ ){0,2}?experts\b")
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
    # (variante) sinais mais fracos de validação
    "demonstração": rx(r"\b(demonstrat\w*|effectiveness|show(s|n)? that|results (show|demonstrate|indicate|"
                        r"reveal)|achiev\w*|improv\w*)\b"),
    "código/demo": rx(r"\b(code (available|is available)|demos?|available at|https?://\S+)"),
    "estudo de caso": rx(r"\b(case stud(y|ies)|qualitative|examples?|zero-?shot|tasks?)\b"),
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
    # (variante) não exige palavra de execução nem verbo de proposta
    s["orquestrador"] = bool(frase_ctrl) and bool(FERRAMENTAS_INVOCADAS.search(a))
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
    nomeados = distintos(COMPONENTE_NOMEADO, a) | distintos(COMPONENTE_AGENTE, a)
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
    return s


# =====================================================================================
# REQUISITOS DE EVIDÊNCIA POR ARQUÉTIPO
# Cada função devolve (é_candidato, lista_do_que_falta, evidência).
# =====================================================================================
def requisitos_a(s):
    candidato = s["rev_forte_titulo"] or s["rev_resumo"] or s["sintese_padroes"] or \
        (s["rev_fraca_titulo"] and s["rev_resumo"])
    if not candidato:
        return False, [], ""
    sintese = s["sintese_padroes"]
    falta = []
    if not (s["rev_forte_titulo"] or (sintese and (s["padrao_titulo"] or s["tema_arq_titulo"]))):
        falta.append("termo forte de revisão no título (survey, review, taxonomy, overview...)")
    if not (s["rev_resumo"] or sintese):
        falta.append("o resumo não se declara revisão/síntese")
    if not s["org_a"]:
        falta.append("o resumo não menciona organização arquitetural")
    if not (s["mm_forte"] or s["agente_titulo"] or s["cognitivo_titulo"] or s["padrao_titulo"]):
        falta.append("entrada multimodal forte (LLM só textual, sem agentes/paradigma cognitivo no título)")
    if not (s["metodo_a"] or sintese):
        falta.append("sinal de método ou análise")
    if not (s["mm_titulo"] or s["llm_titulo"] or s["agente_titulo"] or s["cognitivo_titulo"] or
            s["padrao_titulo"]):
        falta.append("o título não ancora o tema em multimodal, LLM, agentes ou paradigma cognitivo")
    if s["avaliacao"] and not s["rev_resumo"]:
        falta.append("é avaliação de desempenho de modelos, não revisão")
    ev = trecho(REVISAO_FORTE_TITULO, FALSA_REVISAO.sub(" ", s["t"])) or trecho(REVISAO_RESUMO, s["a"]) or \
        trecho(SINTESE_PADROES, s["a"])
    return True, falta, ev


def requisitos_b(s):
    orq = s["orquestrador"]
    candidato = ((s["agente_titulo"] or s["agente_n"] >= 2) and (s["llm"] or s["mm_fraco"])) or orq
    if not candidato:
        return False, [], ""
    falta = []
    excecao_padrao = s["padrao_titulo"] and (s["componentes_n"] >= 1 or s["arquitetura_n"] >= 1)
    if not (s["llm_estrito"] or orq):
        falta.append("o resumo não indica uso de LLM/MLLM")
    if s["agente_nao_llm_titulo"] and not s["llm_titulo"] and not orq:
        falta.append("agente no sentido de RL/otimização/predição, não de LLM")
    # UM dos dois: (a) agent no título e >= 3 menções; OU (b) LLM orquestrador de >= 2 ferramentas/modelos
    # (variante) "agent" no título OU pelo menos 3 menções no resumo
    via_agente = (s["agente_titulo"] and s["agente_n"] >= B_MIN_MENCOES_AGENTE) or s["agente_n"] >= 3
    if not (via_agente or orq):
        if not s["agente_titulo"]:
            falta.append("“agent” não aparece no título e o resumo não descreve um LLM orquestrando "
                         f"{B_MIN_FERRAMENTAS}+ ferramentas/modelos")
        else:
            falta.append(f"agente pouco central no resumo ({s['agente_n']} menções; mínimo {B_MIN_MENCOES_AGENTE})")
    # no LLM orquestrador, o LLM controlador e as ferramentas/modelos invocados são os componentes, e a
    # execução descrita é o fluxo
    # (variante) "multi-agent" no título + LLM dispensa a contagem de componentes
    multi_titulo = bool(re.search(r"\bmulti-?agents?\b", s["t"], re.I)) and s["llm_estrito"]
    if not excecao_padrao and not orq and not multi_titulo and \
            not (s["componentes_n"] >= B_MIN_COMPONENTES and s["fluxo"]):
        falta.append(f"pelo menos {B_MIN_COMPONENTES} componentes distintos e o fluxo entre eles")
    if not s["termo_arq"]:
        falta.append("o resumo não cita arquitetura/organização")
    if not (s["mm_forte"] or s["padrao_titulo"]):
        falta.append("entrada multimodal forte")
    if s["decl_fw_tecnica"] or s["tecnica_fw_titulo"]:
        falta.append("o “framework” é procedimento de treino/avaliação")
    if len(s["tecnica"]) > CE_MAX_TECNICA or (s["tecnica_titulo"] and not s["fw_titulo"]):
        falta.append("resumo dominado por técnica de ML (EC1)")
    if orq and not via_agente:
        ev = f"LLM orquestrador que invoca {s['orquestrador_ev']}"
    else:
        ev = trecho(AGENTE, s["t"]) + (f" com componentes ({s['componentes_ev']})" if s["componentes_ev"] else "")
    return True, falta, ev


def requisitos_ce(s):
    pacote = s["dataset_principal"] and (s["decl_fw"] or s["decl_modelo"]) and s["mm_forte"]
    candidato = s["decl_fw"] or s["fw_titulo"] or s["decl_fw_tecnica"] or pacote or \
        (s["mm_fraco"] and (s["decl_modelo"] or s["componentes_n"] >= 1))
    if not candidato:
        return False, [], "", False
    falta = []
    # (variante) "approach/method" vale como declaração quando não há rede/perda/treino
    abordagem_sem_treino = s["decl_modelo"] and (s["sem_treino"] or not s["treino_rede"])
    if not s["decl_fw"] and not pacote and not abordagem_sem_treino:
        if s["decl_fw_tecnica"] or s["tecnica_fw_titulo"]:
            falta.append("o “framework” declarado é procedimento de treino/avaliação")
        elif s["decl_modelo"]:
            falta.append("os autores declaram rede/modelo/método, não framework/sistema/arquitetura")
        else:
            falta.append("declaração explícita de framework/sistema/arquitetura")
    processamento = s["fusao"] or s["agente_n"] >= 1 or s["engenharia"] or s["arquitetura_n"] >= 1
    if not ((s["componentes_n"] >= 1 or s["fluxo"] or processamento) and (s["entrada"] or s["saida"])):
        falta.append("organização de ponta a ponta (entradas, componentes/fusão e saída)")
    if not s["termo_arq"]:
        falta.append("o resumo não cita arquitetura/organização")
    if not (s["mm_forte"] or s["mm_fraco"] or s["llm_estrito"]):  # (variante) aceita LLM ou multimodal fraco
        falta.append("entrada multimodal (ou LLM)")
    if len(s["validacao"]) < CE_MIN_VALIDACAO:
        falta.append(f"validação robusta ({len(s['validacao'])} sinal(is); mínimo {CE_MIN_VALIDACAO})")
    if s["dataset_principal"] and not pacote:
        falta.append("a contribuição principal é dataset/benchmark")
    if len(s["tecnica"]) > CE_MAX_TECNICA:
        falta.append(f"resumo dominado por técnica de ML ({len(s['tecnica'])} termos: {', '.join(s['tecnica'][:5])})")
    if s["tecnica_titulo"] and not s["fw_titulo"]:
        falta.append("título dominado por técnica de ML, sem framework/sistema")
    ev = s["decl_ev"] or trecho(FRAMEWORK_TITULO, s["t"])
    if s["componentes_ev"]:
        ev += f" com componentes ({s['componentes_ev']})"
    return True, falta, ev, pacote


def requisitos_d(s):
    candidato = s["rag_verdade"] or (s["rag_n"] >= 2 and (s["llm"] or s["rag_titulo"]))
    if not candidato:
        return False, [], ""
    falta = []
    if not s["rag_verdade"]:
        falta.append("recuperação é tarefa (image/cross-modal retrieval, hashing), não RAG"
                     if s["tarefa_recuperacao"] else "RAG de verdade (recuperação usada por LLM para gerar texto)")
    if not s["llm_estrito"]:
        falta.append("LLM/geração não está envolvido")
    if not s["nao_texto"]:
        falta.append("entradas não textuais ou heterogêneas")
    if not s["saida_texto"]:
        falta.append("saída em texto")
    if s["rag_n"] < D_MIN_MENCOES_RAG:
        falta.append(f"recuperação pouco central ({s['rag_n']} menções; mínimo {D_MIN_MENCOES_RAG})")
    # UM dos dois: (a) >= 2 componentes e estrutura declarada ou RAG no título; OU (b) sistema/framework RAG
    # declarado, RAG no título e entradas multimodais nomeadas no resumo
    via_componentes = max(s["comp_rag_n"], s["componentes_n"]) >= D_MIN_COMPONENTES and \
        (s["decl_fw"] or s["rag_titulo"])
    via_declaracao = s["decl_fw"] and bool(RAG_DE_VERDADE.search(s["t"])) and \
        len(modalidades(s["a"])) >= 2 and bool(modalidades(s["a"]) - {"texto"})
    if not (via_componentes or via_declaracao):
        falta.append(f"pelo menos {D_MIN_COMPONENTES} componentes distintos (retriever, gerador...), ou sistema RAG "
                     "declarado com RAG no título e entradas multimodais nomeadas")
    if len(s["validacao"]) < D_MIN_VALIDACAO:
        falta.append(f"validação ({len(s['validacao'])} sinal(is); mínimo {D_MIN_VALIDACAO})")
    if len(s["tecnica"]) > CE_MAX_TECNICA or (s["tecnica_titulo"] and not s["fw_titulo"]):
        falta.append("resumo dominado por técnica de ML (EC1)")
    return True, falta, trecho(RAG_DE_VERDADE, s["ta"]) or trecho(MENCAO_RECUPERACAO, s["a"])


# =====================================================================================
# DECISÃO
# =====================================================================================
def ics(s, extras=()):
    lista = ["IC4", "IC5"]
    if s["mm_fraco"] or s["llm"] or s["agente_titulo"] or s["agente_n"]:
        lista.append("IC7")
    if s["engenharia"]:
        lista.append("IC2")
    lista += list(extras)
    ordem = ["IC1", "IC2", "IC3", "IC4", "IC5", "IC7", "IC8", "IC9"]
    return [x for x in ordem if x in set(lista)]


def resultado(cls, code, ic, ec, just):
    return {"classification": cls, "code": code, "ic": ic, "ec": ec, "justificativa": just}


def classificar(titulo, resumo, idioma=""):
    s = extrair(titulo, resumo, idioma)

    # 1. N0
    if s["n0"]:
        return resultado("no", "N0", [], [], "Registro sem título, que não é artigo (anais, editorial, errata, "
                                              "retratação) ou que não está em inglês.")

    # 2. NIC7
    if s["mm_nao_comp"]:
        return resultado("no", "NIC7", ["IC5"], [], f"“Multimodal” em sentido não computacional "
                                                    f"({trecho(MM_NAO_COMPUTACIONAL, s['ta'])}).")
    if not (s["mm_fraco"] or s["llm"] or s["agente_titulo"] or s["agente_n"]):
        return resultado("no", "NIC7", ["IC5"], [], "Título e resumo não trazem dados/modelos multimodais, "
                                                    "LLM nem agentes.")

    # resumo ausente: decide pelo título; sem exclusão clara, maybe
    if not s["tem_resumo"]:
        return resultado("maybe", "M", ics(s), [], "Resumo ausente ou truncado: decidido pelo título, que "
                                                   "não traz motivo claro de exclusão.")

    # 3. A: estudo secundário
    cand_a, falta_a, ev_a = requisitos_a(s)
    if cand_a:
        if s["dominio_titulo"] and not s["tema_arq_titulo"] and not s["padrao_titulo"]:
            return resultado("no", "EC2", ics(s, ["IC3"]), ["EC2"],
                             f"Revisão de um domínio de aplicação ({trecho(DOMINIO, s['t'])}), com a IA como "
                             f"ferramenta, sem foco arquitetural.")
        if not falta_a:
            return resultado("yes", "A", ics(s, ["IC1", "IC3", "IC8"]), [],
                             f"Estudo secundário {ev_a} com organização arquitetural no resumo e tema ancorado "
                             f"no título.")

    # 4. NIC1: só quando o resumo NÃO propõe framework ou sistema
    if not s["propoe_sistema"] and not cand_a:
        if s["dataset_principal"] and not s["decl_modelo"]:
            return resultado("no", "NIC1", ics(s), [], f"A contribuição principal é benchmark/dataset "
                                                       f"({trecho(DATASET_TITULO, s['t']) or trecho(DATASET_PRINCIPAL, s['a'])}), sem framework.")
        if s["avaliacao"] and not s["decl_modelo"] and s["componentes_n"] < 2:  # (variante)
            return resultado("no", "NIC1", ics(s), [], "Avalia ou compara modelos existentes, sem propor "
                                                       "framework ou sistema.")
        if s["seguranca"]:
            return resultado("no", "NIC1", ics(s), [], f"Foco em segurança/robustez/viés/alucinação "
                                                       f"({trecho(SEGURANCA, s['ta'])}), sem framework.")
        if s["estreita"]:
            return resultado("no", "NIC1", ics(s), [], f"Técnica estreita ({trecho(TECNICA_ESTREITA, s['ta'])}), "
                                                       f"sem framework ou sistema.")

    # 5. B, C, D, E (ordem do prompt; A já foi tratado)
    cand_b, falta_b, ev_b = requisitos_b(s)
    if cand_b and not falta_b:
        return resultado("yes", "B", ics(s, ["IC1", "IC8"]), [], f"Sistema de agentes LLM/MLLM: {ev_b}.")

    cand_ce, falta_ce, ev_ce, pacote = requisitos_ce(s)
    tipo_c = s["engenharia"] or s["llm_estrito"] or bool(SISTEMA_C.search(s["decl_obj"] + " " + s["t"]))
    if cand_ce and not falta_ce and tipo_c and not pacote:
        return resultado("yes", "C", ics(s, ["IC1", "IC8"]), [],
                         f"Framework/sistema declarado: {ev_ce}; {len(s['validacao'])} sinais de validação.")

    cand_d, falta_d, ev_d = requisitos_d(s)
    if cand_d and not falta_d:
        return resultado("yes", "D", ics(s, ["IC1", "IC8", "IC9"]), [],
                         f"RAG com entrada não textual e saída em texto ({ev_d}); {s['rag_n']} menções a "
                         f"recuperação, {len(s['validacao'])} sinais de validação.")

    if cand_ce and not falta_ce:
        just = ("Pacote de domínio (dados + benchmark + modelo multimodal) como framework unificado: "
                if pacote else "Framework/sistema multimodal declarado: ")
        return resultado("yes", "E", ics(s, ["IC1", "IC8"]), [],
                         f"{just}{ev_ce}; {len(s['validacao'])} sinais de validação.")

    # (variante) tolerância: candidato a que faltam até TOLERANCIA requisitos "brandos" vira yes
    def brandos(falta):
        duros = ("técnica de ML", "dataset/benchmark", "procedimento de treino", "RL/otimização", "avaliação de desempenho", "não RAG", "RAG de verdade", "contribuição principal")
        return [x for x in falta if not any(d in x for d in duros)] == falta and len(falta) <= TOLERANCIA
    tolerados = []
    if cand_a and not (s["dominio_titulo"] and not s["tema_arq_titulo"]):
        tolerados.append(("A", falta_a, ["IC1", "IC3", "IC8"]))
    if cand_b:
        tolerados.append(("B", falta_b, ["IC1", "IC8"]))
    if cand_ce and not pacote:
        tolerados.append(("C" if tipo_c else "E", falta_ce, ["IC1", "IC8"]))
    if cand_d:
        tolerados.append(("D", falta_d, ["IC1", "IC8", "IC9"]))
    for cod, falta, ic_extra in tolerados:
        if brandos(falta):
            return resultado("yes", cod, ics(s, ic_extra), [], f"Arquétipo {cod} com tolerância: faltou só "
                             + "; ".join(falta) + ".")

    # 6. Exclusões EC1, EC2, EC5, NIC8
    titulo_de_tecnica = s["tecnica_titulo"] and not s["fw_titulo"]
    # "abordagem/método" só é EC1 firme se o resumo também traz rede, perda, pesos ou treino; sistema sem treino
    # que compõe modelos/ferramentas prontos não é EC1
    modelo_treinado = s["decl_modelo"] and not s["decl_fw"] and s["treino_rede"] and not s["sem_treino"]
    ec1 = modelo_treinado or len(s["tecnica"]) > CE_MAX_TECNICA or titulo_de_tecnica or \
        s["decl_fw_tecnica"] or (not s["mm_forte"] and not s["llm"] and not s["agente_n"])
    if s["sem_treino"] and (s["orquestrador"] or FERRAMENTAS_INVOCADAS.search(s["a"])):
        ec1 = False
    sistema_llm = cand_b or (cand_d and s["rag_verdade"])
    if ec1 and not cand_a and not (sistema_llm and not titulo_de_tecnica and len(s["tecnica"]) <= CE_MAX_TECNICA):
        if titulo_de_tecnica:
            motivo = f"título dominado por técnica ({trecho(TECNICA_TITULO, s['t'])})"
        elif len(s["tecnica"]) > CE_MAX_TECNICA:
            motivo = f"vocabulário de treino domina o resumo ({', '.join(s['tecnica'][:5])})"
        elif s["decl_fw_tecnica"]:
            motivo = "o “framework” é um procedimento de treino/avaliação"
        elif modelo_treinado:
            motivo = f"apresentado como rede/modelo/método com treino/rede ({trecho(DECLARA_MODELO, s['a'], 70)})"
        else:
            motivo = "uma só modalidade, sem LLM nem agentes"
        return resultado("no", "EC1", ics(s), ["EC1"], f"Modelo de ML sem contribuição de sistema: {motivo}.")

    if s["dominio_titulo"] and s["dominio_n"] >= 2 and not s["propoe_sistema"] and s["componentes_n"] < 2 and \
            not s["termo_arq"] and not cand_a and not (s["llm_estrito"] or s["agente_n"]):  # (variante)
        return resultado("no", "EC2", ics(s), ["EC2"], f"Foco na aplicação de domínio "
                                                       f"({trecho(DOMINIO, s['t'])}), sem insight arquitetural.")

    if s["conceitual"] and not s["validacao"] and not s["execucao_ou_resultado"] and not cand_a:
        return resultado("no", "EC5", ics(s), ["EC5"], f"Proposta só conceitual ({trecho(CONCEITUAL, s['a'])}), "
                                                       f"sem implementação nem validação.")

    if s["propoe_sistema"] and s["componentes_n"] == 0 and not s["fluxo"] and not cand_a:
        return resultado("no", "NIC8", ics(s), [], "Propõe framework/sistema, mas o resumo não cita nenhum "
                                                   "componente nem organização.")

    # 7. maybe: o que faltou para o arquétipo mais próximo
    extras = []
    if cand_a:
        extras.append("IC3")
    if s["componentes_n"] >= 1 and s["termo_arq"]:
        extras.append("IC8")
    if s["rag_verdade"] and s["nao_texto"]:
        extras.append("IC9")
    for nome, cand, falta in (("A", cand_a, falta_a), ("B", cand_b, falta_b), ("C/E", cand_ce, falta_ce),
                              ("D", cand_d, falta_d)):
        if cand:
            return resultado("maybe", "M", ics(s, extras), [],
                             f"Encaixa no arquétipo {nome}, mas falta: " + "; ".join(falta[:3]) + ".")
    return resultado("maybe", "M", ics(s, extras), [],
                     "Não se encaixa claramente em nenhum arquétipo nem tem motivo claro de exclusão.")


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
    ap = argparse.ArgumentParser(description="nova_triagem_v20: variante abrangente da triagem por título + resumo (novo-prompt.md), "
                                             "determinística, sem Claude.")
    ap.add_argument("entrada", nargs="?", help="planilha CSV")
    ap.add_argument("-o", "--saida", help="CSV de saída (padrão: <entrada>_nova_triagem_v20.csv)")
    ap.add_argument("--filtro", default="yes,maybe",
                    help="valores da coluna de classificação do título que são avaliados (padrão: yes,maybe)")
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
              f"{r['justificativa']}")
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
    if i_cls is None:
        print("Aviso: sem coluna de classificação do título; todas as linhas são avaliadas.", file=sys.stderr)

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

    saida = args.saida or os.path.splitext(args.entrada)[0] + "_nova_triagem_v20.csv"
    sel, aval = set(selecionados), set(avaliar)
    contagem = Counter()
    with open(saida, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=sep, lineterminator="\n")
        w.writerow(colunas + COLUNAS_NOVAS)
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
            elif n in sel and dup:
                vals = ["no", "EC3", "", "EC3", f"Duplicata de {dup}.", "no"]
                crit = criterios_decisivos("no", "EC3", [], ["EC3"])
            elif n in sel:
                vals, crit = [""] * 6, ""  # fora da amostra
            else:
                vals, crit = ["", "", "", "", "", "no" if i_cls is not None else ""], ""
            if n in sel and vals[0]:
                contagem[(vals[0], vals[1])] += 1
            w.writerow(linha + [dup] + vals + [crit])

    print("\nResultado:", file=sys.stderr)
    for cls in ("yes", "maybe", "no"):
        cods = sorted(((c, q) for (k, c), q in contagem.items() if k == cls), key=lambda x: -x[1])
        if cods:
            print(f"  {cls:<5} {sum(q for _, q in cods):>6}   " + " · ".join(f"{c} {q}" for c, q in cods),
                  file=sys.stderr)
    print(f"Saída gravada em: {saida} ({time.time() - inicio:.0f} s)", file=sys.stderr)


if __name__ == "__main__":
    main()
