"""
Pedagogical Transcript Sanitizer & Math Phonetic Engine
========================================================
- Strips YouTuber brandings & identities (Yvan Monka, Florence Raffin, Romain Bourdel,
  Amélie Vioux, Médusaces, BBC Learning English, mmmEnglish, etc.)
- Eliminates platform noise (abonnements, cloche, pouce bleu, sponsors, liens description,
  PDF promos, English subscribe/like/bell/comment CTAs) with BOUNDED regexes so unpunctuated
  auto-captions are never truncated!
- Removes oral parasites ('euh', 'ben', 'voilà voilà', etc.)
- Strips Markdown formatting (**, __, #, backticks, links, URLs)
- Converts mathematical & scientific formulas (LaTeX + Unicode + ASCII math) into natural
  spoken oral French/English with ZERO raw LaTeX/Markdown leaks
  (Strictly complying with ILLIMMI layer2_audio_system.md Rules 7 & 8)
- Preserves full authentic teacher explanations & examples (no destructive 380-word truncation)
- Provides `TranscriptSanitizer.quality_audit()` for automated quality gating.
"""

import html
import re
import sys
from typing import Any, Dict, List, Optional

if sys.platform == "win32":
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if sys.stderr and hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# ---------------------------------------------------------------------------
# 1. Creator names & channel signatures to purge (BOUNDED — never eats prose)
# ---------------------------------------------------------------------------
CREATOR_NAME_CORE = (
    r"yvan\s+monka"
    r"|m@ths[\s\-]*et[\s\-]*tiques(?:\.fr)?"
    r"|maths[\s\-]*et[\s\-]*tiques(?:\.fr)?"
    r"|florence\s+raffin"
    r"|romain\s+bourdel"
    r"|paul\s+olivier"
    r"|e[\-\s]?profs"
    r"|physique[\s\-]+chimie\s+facile"
    r"|am[eé]lie\s+vioux"
    r"|m[eé]dusaces?"
    r"|m[eé]dusae"
    r"|commentairecompos[eé](?:\.fr)?"
    r"|commentaire\s+et\s+dissertation"
    r"|english\s+with\s+lucy"
    r"|bbc\s+learning\s+english"
    r"|learn\s+english\s+with\s+emma"
    r"|mmmenglish"
    r"|engvid"
    r"|jaicompris(?:\.com)?"
    r"|j['’]ai\s+compris(?:\.com)?"
    r"|exo7"
    r"|maths[\-\s]cours(?:\.fr)?"
    r"|hedacademy"
    r"|mathrix"
    r"|les\s+bons\s+profs"
    r"|lumni"
)

YOUTUBER_NAMES_PATTERNS = [
    # Intro forms like "c'est Yvan Monka de m@ths-et-tiques" or "I'm Emma from mmmEnglish"
    rf"(?i)\b(?:c['’]est|je\s+suis|avec|par|de\s+la\s+cha[îi]ne|du\s+site)\s+(?:{CREATOR_NAME_CORE})(?:\s+(?:de|du|sur)\s+(?:{CREATOR_NAME_CORE}))?",
    rf"(?i)\b(?:i['’]?m|i\s+am|this\s+is)\s+(?:emma|lucy|tom|sam|beth|phil|georgie|neil)\s+(?:from|at|with)\s+(?:{CREATOR_NAME_CORE})\b",
    rf"(?i)\b(?:from|on|with|by)\s+(?:{CREATOR_NAME_CORE})\b",
    rf"(?i)\b(?:{CREATOR_NAME_CORE})\b",
]

# ---------------------------------------------------------------------------
# 2. YouTube platform noise (FR + EN, BOUNDED to promo clause only!)
# ---------------------------------------------------------------------------
PLATFORM_NOISE_PATTERNS = [
    # French subscribe / bell / likes / comments / links / promos
    r"(?i)\b(?:n['’]h[eé]sitez?\s+pas\s+[àa]\s+|pensez?\s+[àa]\s+|pense\s+[àa]\s+|oubliez?\s+pas\s+de\s+)?(?:vous\s+abonner|t['’]abonner|abonne[\-\s]toi|abonnez[\-\s]vous)(?:\s+[àa]\s+(?:la|ma|cette|notre)\s+cha[îi]ne(?:\s+youtube)?)?",
    r"(?i)\b(?:et\s+)?(?:activez?|active|cliquez?\s+sur)\s+(?:la\s+)?(?:petite\s+)?cloche(?:\s+des\s+notifications)?",
    r"(?i)\b(?:la\s+)?petite\s+cloche(?:\s+des\s+notifications)?",
    r"(?i)\b(?:mettez?|mets|laissez?|laisse|l[aâ]chez?|l[aâ]che)\s+(?:un\s+)?(?:gros\s+|petit\s+)?(?:pouce\s+bleu|j['’]aime|like|pouce\s+en\s+l['’]air)",
    r"(?i)\b(?:un\s+)?pouce\s+(?:bleu|en\s+l['’]air)\b",
    r"(?i)\b(?:mettez?|mets|laissez?|laisse|dis[\-\s]moi|dites[\-\s]moi|[eé]cris|[eé]crivez|proposer?\s+(?:tes|vos)\s+r[eé]ponses)[^.!?\n]{0,40}\b(?:en\s+commentaires?|dans\s+les\s+commentaires)\b",
    r"(?i)\b(?:en\s+commentaires?|dans\s+les\s+commentaires)\b",
    r"(?i)\b(?:le\s+lien\s+(?:est\s+|se\s+trouve\s+)?dans\s+la\s+description(?:\s+de\s+la\s+vid[eé]o)?|dans\s+la\s+description(?:\s+de\s+la\s+vid[eé]o)?|en\s+barre\s+d['’]info|cliquez?\s+sur\s+le\s+lien(?:\s+en\s+description)?)",
    r"(?i)\b(?:t[eé]l[eé]chargez?|t[eé]l[eé]charge)\s+(?:la\s+fiche(?:\s+en\s+description)?|le\s+pdf(?:\s+gratuit)?)",
    r"(?i)\b(?:mon\s+livre|mon\s+cahier\s+d['’]exercices|le\s+pdf\s+gratuit)\b",
    r"(?i)\b(?:merci\s+[àa]\s+notre\s+sponsor|code\s+promo|partenaire\s+de\s+cette\s+vid[eé]o)[^.!?\n]{0,50}",
    r"(?i)\b(?:bienvenue\s+sur\s+(?:ma|la|cette|notre)\s+cha[îi]ne(?:\s+youtube)?|sur\s+(?:ma|la|cette)\s+cha[îi]ne(?:\s+youtube)?)",
    r"(?i)\b(?:cliquez?\s+ici|(?:retrouvez?|suivez?|rejoins)[\-\s](?:moi|nous)\s+sur\s+(?:instagram|tiktok|facebook|twitter|discord|snapchat|youtube))\b",
    r"(?i)\b(?:on\s+vous\s+a\s+mis\s+des\s+exercices\s+en\s+dessous)\b",
    # English subscribe / bell / likes / comments / links / promos
    r"(?i)\b(?:don['’]t\s+forget\s+to\s+|make\s+sure\s+(?:you\s+|to\s+)?|please\s+)?(?:subscribe(?:\s+to\s+(?:my|this|the|our)\s+channel)?|hit\s+the\s+subscribe\s+button)",
    r"(?i)\b(?:hit|click|ring|turn\s+on|press)\s+the\s+(?:notification\s+)?bell(?:\s+icon)?",
    r"(?i)\b(?:give\s+(?:this\s+video\s+)?a\s+thumbs\s+up|(?:hit|smash|click)\s+the\s+like\s+button)",
    r"(?i)\b(?:leave\s+(?:me\s+)?a\s+comment(?:\s+below)?|let\s+me\s+know\s+in\s+the\s+comments(?:\s+below)?|down\s+in\s+the\s+comments(?:\s+section)?)",
    r"(?i)\b(?:the\s+link\s+(?:is\s+)?in\s+the\s+description(?:\s+box)?|in\s+the\s+description\s+(?:box|below)|click\s+the\s+link\s+(?:below|in\s+the\s+description))",
    r"(?i)\b(?:welcome\s+(?:back\s+)?to\s+(?:my|this|the)\s+(?:youtube\s+)?channel)\b",
    r"(?i)\b(?:follow\s+(?:me|us)\s+on\s+(?:instagram|tiktok|facebook|twitter))\b",
    r"(?i)\b(?:thank\s+you\s+to\s+our\s+sponsor|promo\s+code|sponsored\s+by)[^.!?\n]{0,50}",
]

# Caption non-speech tags ([Musique], [Music], [Applaudissements], >> speaker markers)
CAPTION_NOISE_PATTERNS = [
    r"\[(?:musique|music|applaudissements|applause|rires|laughter|bruit|silence|son|intro|outro|g[eé]n[eé]rique|sous[\-\s]titres|inaudible|__+|\s*)\]",
    r"(?m)^\s*>>+\s*",
    r"\s+>>+\s+",
]

# Spoken oral parasites
PARASITE_PATTERNS_FR = [
    r"(?i)\b(?:euh+|heu+|ben|bah|ouais|voil[aà]\s+voil[aà]|hop\s+l[aà])\b",
    r"(?i)\b(?:bon\s+alors\s+voil[aà]|alors\s+bon|bon\s+alors)\b",
]

PARASITE_PATTERNS_EN = [
    r"(?i)\b(?:umm+|uhh+|err+)\b",
]

# ---------------------------------------------------------------------------
# 3. Oral Phonetic Math & Science Mappings (FR + EN)
#    Strictly complies with ILLIMMI layer2_audio_system.md Rules 7 & 8
# ---------------------------------------------------------------------------
MATH_PHONETIC_REPLACEMENTS_FR = [
    # LaTeX formatting wrappers (unwrap first)
    (r"\\(?:text|mathrm|mathbf|mathit|operatorname|mathcal)\{([^{}]+)\}", r"\1"),
    (r"\\(?:left|right|big|Big|bigg|Bigg)\b", ""),
    (r"\\(?:quad|qquad|,|;|!)\b", " "),

    # Sequences & indices
    (r"\bu_\{n\s*\+\s*1\}|\bu_n\+1\b", "u indice n plus 1"),
    (r"\bu_\{n\s*-\s*1\}|\bu_n-1\b", "u indice n moins 1"),
    (r"\bu_n\b", "u indice n"),
    (r"\bu_0\b", "u zéro"),
    (r"\bu_1\b", "u un"),
    (r"\bv_\{n\s*\+\s*1\}|\bv_n\+1\b", "v indice n plus 1"),
    (r"\bv_n\b", "v indice n"),
    (r"\bv_0\b", "v zéro"),
    (r"\bw_n\b", "w indice n"),
    (r"\b([a-zA-Z])_\{([^{}]+)\}", r"\1 indice \2"),
    (r"\b([a-zA-Z])_([0-9nijk])\b", r"\1 indice \2"),

    # Functions, derivatives & limits
    (r"f''\(x\)", "f seconde de x"),
    (r"f'\(x\)", "f prime de x"),
    (r"\bf\(x\)", "f de x"),
    (r"\bg\(x\)", "g de x"),
    (r"\bh\(x\)", "h de x"),
    (r"\\?lim_\{x\s*\\?(?:to|rightarrow)\s*\+?\\?infty\}\s*", "la limite quand x tend vers plus l'infini "),
    (r"\\?lim_\{x\s*\\?(?:to|rightarrow)\s*-\\?infty\}\s*", "la limite quand x tend vers moins l'infini "),
    (r"\\?lim_\{x\s*\\?(?:to|rightarrow)\s*([^{}]+)\}\s*", r"la limite quand x tend vers \1 "),
    (r"\\lim\b", "limite"),
    (r"\blimite\s+en\s+\+inf(?:ini)?\b", "limite en plus l'infini"),
    (r"\blimite\s+en\s+-inf(?:ini)?\b", "limite en moins l'infini"),
    (r"\+\s*(?:\\infty|∞)", "plus l'infini"),
    (r"-\s*(?:\\infty|∞)", "moins l'infini"),
    (r"\\infty|∞", "l'infini"),

    # Powers & Roots
    (r"\bx\^\{?2\}?\b", "x au carré"),
    (r"\bx\^\{?3\}?\b", "x au cube"),
    (r"([a-zA-Z0-9])²", r"\1 au carré"),
    (r"([a-zA-Z0-9])³", r"\1 au cube"),
    (r"([a-zA-Z0-9])\^\{?2\}?\b", r"\1 au carré"),
    (r"([a-zA-Z0-9])\^\{?3\}?\b", r"\1 au cube"),
    (r"([a-zA-Z0-9])\^\{?n\}?\b", r"\1 puissance n"),
    (r"([a-zA-Z0-9])\^\{([^{}]+)\}", r"\1 puissance \2"),
    (r"([a-zA-Z0-9])\^(-?[a-zA-Z0-9]+)", r"\1 puissance \2"),
    (r"\\?sqrt\{([^{}]+)\}", r"racine carrée de \1"),
    (r"\\?sqrt\s*([a-zA-Z0-9]+)", r"racine carrée de \1"),
    (r"√\s*\(([^)]+)\)", r"racine carrée de \1"),
    (r"√\s*([a-zA-Z0-9]+)", r"racine carrée de \1"),

    # Vectors & Greek / Geometry
    (r"\\(?:vec|overrightarrow)\{([^{}]+)\}", r"vecteur \1"),
    (r"\b([A-Z]{2})\s+vecteur\b", r"vecteur \1"),
    (r"\\Delta\b|Δ", "delta"),
    (r"\\pi\b|π", "pi"),
    (r"\\alpha\b|α", "alpha"),
    (r"\\beta\b|β", "bêta"),
    (r"\\gamma\b|γ", "gamma"),
    (r"\\lambda\b|λ", "lambda"),
    (r"\\theta\b|θ", "thêta"),
    (r"\\omega\b|ω", "oméga"),
    (r"\\Omega\b|Ω", "ohm"),
    (r"\\mu\b|µ", "mu"),
    (r"\\sigma\b|σ", "sigma"),
    (r"\\rho\b|ρ", "rhô"),
    (r"\\phi\b|φ", "phi"),
    (r"\\(?:var)?epsilon\b|ε", "epsilon"),

    # Operators & Logic (backslash mandatory for short LaTeX tokens)
    (r"\\iff\b|\\Longleftrightarrow\b|<=>|⇔", " ce qui équivaut à "),
    (r"\\implies\b|\\Rightarrow\b|=>|⇒", " donc "),
    (r"\\to\b|\\rightarrow\b|→", " tend vers "),
    (r"\\forall\b|∀", "pour tout "),
    (r"\\exists\b|∃", "il existe "),
    (r"\\in\b|∈", " appartient à "),
    (r"\\notin\b|∉", " n'appartient pas à "),
    (r"\\le\b|\\leq\b|\\leqslant\b|<=|≤|⩽", " inférieur ou égal à "),
    (r"\\ge\b|\\geq\b|\\geqslant\b|>=|≥|⩾", " supérieur ou égal à "),
    (r"\\neq\b|!=|≠", " différent de "),
    (r"\\approx\b|≈", " environ égal à "),
    (r"\\equiv\b|≡", " congru à "),
    (r"\\pm\b|±", " plus ou moins "),
    (r"\\subset\b|⊂", " inclus dans "),
    (r"\\cap\b|∩", " inter "),
    (r"\\cup\b|∪", " union "),
    (r"\\sum\b|∑", "somme "),
    (r"\\int\b|∫", "intégrale "),
    (r"\\prod\b|∏", "produit "),

    # Number sets
    (r"\\mathbb\{R\}", "l'ensemble des réels"),
    (r"\\mathbb\{N\}", "l'ensemble des entiers naturels"),
    (r"\\mathbb\{Z\}", "l'ensemble des entiers relatifs"),
    (r"\\mathbb\{Q\}", "l'ensemble des rationnels"),
    (r"\\mathbb\{C\}", "l'ensemble des complexes"),

    # Logarithm, Exponential, Trig
    (r"\\ln\b|\bln\(", "logarithme népérien "),
    (r"\\log\b", "logarithme "),
    (r"\\exp\b|\bexp\(x\)", "exponentielle "),
    (r"e\^\{?x\}?\b", "exponentielle de x"),
    (r"\\sin\b", "sinus "),
    (r"\\cos\b", "cosinus "),
    (r"\\tan\b", "tangente "),

    # Fractions (applied twice later for shallow nesting)
    (r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"\1 sur \2"),

    # Common physics/math units before generic slash replacement
    (r"\bkm\s*/\s*h\b", "kilomètres par heure"),
    (r"\bm\s*/\s*s\b", "mètres par seconde"),
    (r"\bg\s*/\s*L\b", "grammes par litre"),
    (r"\bmol\s*/\s*L\b", "moles par litre"),
    (r"\b([0-9]+)\s*/\s*([0-9]+)\b", r"\1 sur \2"),
    (r"\b([a-zA-Z])\s*/\s*([a-zA-Z0-9])\b", r"\1 sur \2"),

    # Arithmetic & comparisons
    (r"\\times\b|\\cdot\b|×", " fois "),
    (r"\\div\b|÷", " divisé par "),
    (r"(?<=\s)\*(?=\s)", " fois "),
    (r"([a-zA-Z0-9])\s*\*\s*([a-zA-Z0-9])", r"\1 fois \2"),
    (r"\b([0-9]+)\s*\+\s*([0-9]+)\b", r"\1 plus \2"),
    (r"(?<=\s)\+(?=\s)", " plus "),
    (r"\b([0-9]+)\s*-\s*([0-9]+)\b", r"\1 moins \2"),
    (r"(?<=\s)=(?=\s)", " égal "),
    (r"(?<=\s)<(?=\s)", " inférieur à "),
    (r"(?<=\s)>(?=\s)", " supérieur à "),

    # Intervals
    (r"\[([a-zA-Z0-9\-\+\s,]+)\s*;\s*([a-zA-Z0-9\-\+\s,]+)\]", r"l'intervalle fermé \1 point-virgule \2"),
    (r"\]([a-zA-Z0-9\-\+\s,]+)\s*;\s*([a-zA-Z0-9\-\+\s,]+)\[", r"l'intervalle ouvert \1 point-virgule \2"),
    (r"\[([a-zA-Z0-9\-\+\s,]+)\s*;\s*([a-zA-Z0-9\-\+\s,]+)\[", r"l'intervalle semi-ouvert \1 point-virgule \2"),
    (r"\]([a-zA-Z0-9\-\+\s,]+)\s*;\s*([a-zA-Z0-9\-\+\s,]+)\]", r"l'intervalle semi-ouvert \1 point-virgule \2"),

    # Decimals (FR comma)
    (r"(\d+),(\d+)", r"\1 virgule \2"),
]

MATH_PHONETIC_REPLACEMENTS_EN = [
    (r"\\(?:text|mathrm|mathbf|mathit|operatorname|mathcal)\{([^{}]+)\}", r"\1"),
    (r"\\(?:left|right|big|Big|bigg|Bigg)\b", ""),
    (r"\\(?:quad|qquad|,|;|!)\b", " "),
    (r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"\1 over \2"),
    (r"\\(?:vec|overrightarrow)\{([^{}]+)\}", r"vector \1"),
    (r"\\sqrt\{([^{}]+)\}", r"square root of \1"),
    (r"\\times\b|\\cdot\b|×", " times "),
    (r"\\le\b|\\leq\b|≤|⩽", " less than or equal to "),
    (r"\\ge\b|\\geq\b|≥|⩾", " greater than or equal to "),
    (r"\\neq\b|≠", " not equal to "),
    (r"\\infty|∞", "infinity"),
    (r"\\to\b|\\rightarrow\b|→", " to "),
    (r"([a-zA-Z0-9])²|\b([a-zA-Z0-9])\^\{?2\}?\b", r"\1\2 squared"),
    (r"([a-zA-Z0-9])³|\b([a-zA-Z0-9])\^\{?3\}?\b", r"\1\2 cubed"),
]

# ---------------------------------------------------------------------------
# 4. Quality Audit Detection Patterns
# ---------------------------------------------------------------------------
RAW_LATEX_DETECT_RE = re.compile(
    r"\$"
    r"|\\(?:frac|vec|overrightarrow|sqrt|mathbb|lim|infty|times|cdot|leq?|geq?|neq|approx|equiv|in|notin|subset|cap|cup|iff|implies|forall|exists|sum|int|prod|Delta|pi|alpha|beta|gamma|lambda|theta|omega|Omega|mu|sigma|rho|phi|epsilon|varepsilon|ln|log|exp|sin|cos|tan|text|mathrm|mathbf|left|right|quad|to|rightarrow)\b"
)

RAW_MARKDOWN_DETECT_RE = re.compile(
    r"\*\*"
    r"|__"
    r"|```"
    r"|`"
    r"|^\s*#{1,6}\s+"
    r"|\[[^\]]+\]\(https?://[^)]+\)",
    re.MULTILINE,
)

CREATOR_DETECT_RE = re.compile(rf"(?i)\b(?:{CREATOR_NAME_CORE})\b")

YOUTUBE_NOISE_DETECT_RE = re.compile(
    r"(?i)\b(?:"
    r"pouce\s+bleu"
    r"|petite\s+cloche"
    r"|activez?\s+la\s+cloche"
    r"|vous\s+abonner"
    r"|abonne[\-\s]toi"
    r"|abonnez[\-\s]vous"
    r"|dans\s+la\s+description"
    r"|barre\s+d['’]info"
    r"|subscribe\s+to\s+(?:my|this|the)\s+channel"
    r"|hit\s+the\s+(?:subscribe|like)\s+button"
    r"|notification\s+bell"
    r"|thumbs\s+up"
    r")\b"
)


class TranscriptSanitizer:
    """Purifies raw transcripts into golden, clean, anonymized pedagogical speech."""

    TRANSITION_MARKERS_FR = [
        r"\b(?:aujourd['’]hui\s+nous\s+allons|dans\s+ce\s+cours|dans\s+cette\s+le[çc]on)\b",
        r"\b(?:pour\s+commencer|tout\s+d['’]abord|en\s+premier\s+lieu|premi[èe]rement)\b",
        r"\b(?:rappelons\s+que|rappelons\s+la\s+d[ée]finition|d[ée]finissons|la\s+d[ée]finition\s+est)\b",
        r"\b(?:par\s+exemple|prenons\s+un\s+exemple|consid[ée]rons|regardons\s+ici|sur\s+notre\s+figure)\b",
        r"\b(?:premi[èe]re\s+[ée]tape|deuxi[èe]me\s+[ée]tape|troisi[èe]me\s+[ée]tape|ensuite|de\s+plus|en\s+outre)\b",
        r"\b(?:premi[èe]re\s+question|deuxi[èe]me\s+question|troisi[èe]me\s+question)\b",
        r"(?<!avec\s)\b(?:attention\s+(?:toutefois|ici|aux?|bien|[àa]\s+ne\s+pas)|remarquons\s+que|notons\s+bien)\b",
        r"\b(?:en\s+conclusion|en\s+r[ée]sum[ée]|pour\s+terminer|au\s+final|on\s+retient\s+que)\b",
        r"\b(?:c['’]est[\-\s][àa][\-\s]dire\s+que|ce\s+qui\s+signifie\s+que|ce\s+qui\s+veut\s+dire\s+que)\b",
        r"\b(?:donc\s+on\s+a|par\s+cons[ée]quent|ainsi\s+on\s+obtient|on\s+en\s+d[ée]duit\s+que)\b",
    ]

    TRANSITION_MARKERS_EN = [
        r"\b(?:today\s+we(?:'re|\s+are)\s+going\s+to|in\s+this\s+lesson)\b",
        r"\b(?:first\s+of\s+all|to\s+begin\s+with|firstly|let['’]s\s+start)\b",
        r"\b(?:for\s+example|for\s+instance|let['’]s\s+look\s+at|consider\s+this)\b",
        r"\b(?:secondly|next|furthermore|moreover|in\s+addition|now\s+let['’]s)\b",
        r"\b(?:be\s+careful|notice\s+that|remember\s+that|keep\s+in\s+mind)\b",
        r"\b(?:in\s+conclusion|to\s+summarize|to\s+sum\s+up|finally)\b",
    ]

    # Backward-compatible class attribute alias
    TRANSITION_MARKERS = TRANSITION_MARKERS_FR

    @staticmethod
    def _strip_markdown_and_urls(text: str) -> str:
        # Unescape HTML entities and normalize unicode spaces
        text = html.unescape(text)
        text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")

        # Markdown links [label](url) -> label (MUST run before bare URL stripping)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)

        # Remove remaining bare URLs
        text = re.sub(r"https?://\S+|www\.\S+", " ", text)

        # Code fences and inline backticks
        text = re.sub(r"```[a-zA-Z0-9_\-]*\n?", " ", text)
        text = text.replace("```", " ")
        text = re.sub(r"`([^`]*)`", r"\1", text)
        text = text.replace("`", "")

        # Bold / italic / underline markdown
        text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
        text = re.sub(r"__([^_]+)__", r"\1", text)
        text = text.replace("**", "").replace("__", "")

        # Markdown headings at line starts or inline `# Title`
        text = re.sub(r"(?m)^\s*#{1,6}\s+", "", text)
        text = re.sub(r"(?<=\s)#{1,6}\s+", "", text)
        return text

    @staticmethod
    def _strip_latex_delimiters_and_leftovers(text: str, language: str = "fr") -> str:
        # 1. Unwrap display LaTeX $$...$$ first
        text = re.sub(r"\$\$([^$]+)\$\$", r" \1 ", text)

        # 2. Unwrap inline LaTeX $...$ (Pandoc/LaTeX rule: no whitespace right inside delimiters)
        #    Must run BEFORE currency conversion so "$2x + 3 = 7$" and "$0,5 u_n$" are never corrupted.
        text = re.sub(r"\$(?!\s)([^$\n]+?)(?<!\s)\$", r" \1 ", text)

        # 3. Handle remaining standalone currency like "$50" or "$12.50"
        text = re.sub(r"\$(\d+(?:[.,]\d+)?)\b", r"\1 dollars", text)

        # 4. Strip any residual stray "$"
        text = text.replace("$", " ")
        return text

    @staticmethod
    def _final_latex_sweep(text: str) -> str:
        """Guarantees zero residual LaTeX commands, braces, or stray delimiters survive."""
        # Convert any remaining \cmd{content} -> content
        for _ in range(2):
            text = re.sub(r"\\[a-zA-Z]+\{([^{}]*)\}", r"\1", text)
        # Strip any remaining bare \command tokens
        text = re.sub(r"\\[a-zA-Z]+\b", " ", text)
        # Strip stray LaTeX delimiters/braces/backslashes
        text = text.replace("$", " ").replace("\\", " ")
        text = re.sub(r"[{}]", " ", text)
        # Clean stray markdown markers that could remain
        text = text.replace("**", "").replace("__", "").replace("`", "")
        text = re.sub(r"(?m)^\s*#{1,6}\s+", "", text)
        text = re.sub(r"(?<=\s)#{1,6}\s+", "", text)
        return text

    @classmethod
    def _restore_punctuation_and_sentences(cls, text: str, language: str = "fr") -> List[str]:
        """Transforms continuous speech streams into well-punctuated grammatical sentences."""
        period_count = text.count(".") + text.count("!") + text.count("?")
        word_count = len(text.split())

        if word_count == 0:
            return []

        if period_count > word_count // 25 and period_count >= 5:
            raw_sents = re.split(r"(?<=[.!?])\s+", text)
            clean_sents = []
            for s in raw_sents:
                s = re.sub(r"\s+", " ", s).strip()
                s = re.sub(r"^[.,;:!?\s\-–—]+", "", s).strip()
                if len(s) >= 3:
                    s = s[0].upper() + s[1:]
                    if not s.endswith((".", "!", "?")):
                        s += "."
                    clean_sents.append(s)
            if len(clean_sents) >= 3:
                return clean_sents

        markers = cls.TRANSITION_MARKERS_EN if language == "en" else cls.TRANSITION_MARKERS_FR
        punctuated = text
        for marker in markers:
            punctuated = re.sub(f"(?i)(?<![.!?])\\s+({marker})", r". \1", punctuated)

        raw_chunks = re.split(r"(?<=[.!?])\s+", punctuated)
        sentences: List[str] = []

        if language == "en":
            conj_re = r"(?i)\b(so|therefore|however|then|because|but|now)\b"
            conj_set = {"so", "therefore", "however", "then", "because", "but", "now"}
        else:
            conj_re = r"(?i)\b(alors|donc|ainsi|puis|car|mais|or|ensuite)\b"
            conj_set = {"alors", "donc", "ainsi", "puis", "car", "mais", "or", "ensuite"}

        for chunk in raw_chunks:
            chunk = re.sub(r"\s+", " ", chunk).strip()
            if not chunk:
                continue

            words = chunk.split()
            if len(words) > 35:
                sub_parts = re.split(conj_re, chunk)
                current_sub = ""
                for part in sub_parts:
                    part_str = part.strip()
                    if not part_str:
                        continue
                    if part_str.lower() in conj_set:
                        if len(current_sub.split()) >= 12:
                            sentences.append(current_sub.strip())
                            current_sub = part_str.capitalize() + " "
                        else:
                            current_sub = (current_sub + " " + part_str).strip() + " "
                    else:
                        current_sub = (current_sub + " " + part_str).strip() + " "
                if current_sub.strip():
                    sentences.append(current_sub.strip())
            else:
                sentences.append(chunk)

        # Fallback split for very long sentences without conjunctions (> 50 words)
        # Prefer splitting before natural clause starters rather than between article + noun
        clause_starters = (
            {"we", "you", "they", "it", "this", "that", "here", "when", "if", "now", "let's", "for"}
            if language == "en"
            else {"on", "nous", "vous", "il", "elle", "ils", "elles", "ici", "quand", "si", "maintenant", "voici", "voilà", "c'est", "ce", "cette"}
        )
        balanced_sentences: List[str] = []
        for s in sentences:
            words = s.split()
            if len(words) <= 50:
                balanced_sentences.append(s)
                continue
            start_idx = 0
            while start_idx < len(words):
                remaining = len(words) - start_idx
                if remaining <= 40:
                    balanced_sentences.append(" ".join(words[start_idx:]))
                    break
                # Look for a clause starter between +18 and +36 words
                split_at = None
                for offset in range(20, min(38, remaining - 8)):
                    w_clean = words[start_idx + offset].lower().strip(",;:")
                    if w_clean in clause_starters:
                        split_at = start_idx + offset
                        break
                if split_at is None:
                    split_at = start_idx + 28
                balanced_sentences.append(" ".join(words[start_idx:split_at]))
                start_idx = split_at

        dangling_re = re.compile(r"(?i)^(?:et|ou|mais|donc|or|ni|car|and|or|but|so)[.!?]?$")
        final_sentences: List[str] = []
        for s in balanced_sentences:
            s = re.sub(r"\s+", " ", s).strip()
            s = re.sub(r"^[.,;:!?\s\-–—]+", "", s).strip()
            if not s or len(s) < 3 or dangling_re.match(s):
                continue
            s = s[0].upper() + s[1:]
            if not s.endswith((".", "!", "?")):
                s += "."
            final_sentences.append(s)

        return final_sentences

    @classmethod
    def _group_into_paragraphs(cls, sentences: List[str], language: str = "fr") -> str:
        """Group sentences into natural pedagogical paragraphs (~80-150 words / 3-6 sentences)."""
        if not sentences:
            return ""
        if len(sentences) <= 3:
            return " ".join(sentences)

        markers = cls.TRANSITION_MARKERS_EN if language == "en" else cls.TRANSITION_MARKERS_FR
        marker_start_re = re.compile(r"(?i)^(?:" + "|".join(markers) + r")")

        paragraphs: List[str] = []
        current: List[str] = []
        current_words = 0

        for sent in sentences:
            s_words = len(sent.split())
            is_transition = bool(marker_start_re.search(sent))

            if current and (
                (is_transition and current_words >= 55)
                or current_words + s_words > 145
                or len(current) >= 6
            ):
                paragraphs.append(" ".join(current).strip())
                current = [sent]
                current_words = s_words
            else:
                current.append(sent)
                current_words += s_words

        if current:
            # Merge a tiny trailing orphan sentence into the previous paragraph if short
            if len(paragraphs) >= 1 and current_words < 25:
                paragraphs[-1] = paragraphs[-1] + " " + " ".join(current).strip()
            else:
                paragraphs.append(" ".join(current).strip())

        return "\n\n".join(p for p in paragraphs if p)

    @classmethod
    def sanitize(
        cls,
        raw_text: str,
        course_title: str = "",
        level: str = "Lycée",
        language: str = "fr",
        max_words: Optional[int] = None,
        add_framing: bool = False,
    ) -> str:
        """
        Clean raw teacher transcript into pure, oral pedagogical prose.
        - Preserves full authentic teacher content by default (`max_words=None`).
        - Guarantees zero raw LaTeX, zero Markdown, zero creator names, zero YouTube noise.
        """
        if not raw_text or not raw_text.strip():
            return ""

        text = cls._strip_markdown_and_urls(raw_text)

        # 0. Remove caption tags ([Musique], >>, etc.)
        for pat in CAPTION_NOISE_PATTERNS:
            text = re.sub(pat, " ", text, flags=re.IGNORECASE)

        # 1. Remove YouTuber names and channel brandings (bounded!)
        for pat in YOUTUBER_NAMES_PATTERNS:
            text = re.sub(pat, " ", text)

        # 2. Remove YouTube platform noise (bounded!)
        for pat in PLATFORM_NOISE_PATTERNS:
            text = re.sub(pat, " ", text)

        # 2b. Transform video references into course/lesson references
        if language == "en":
            text = re.sub(r"(?i)\bin\s+this\s+video\b", "in this lesson", text)
            text = re.sub(r"(?i)\bthis\s+video\b", "this lesson", text)
        else:
            text = re.sub(r"(?i)\bdans\s+cette\s+vid[eé]o\b", "dans ce cours", text)
            text = re.sub(r"(?i)\bde\s+cette\s+vid[eé]o\b", "de ce cours", text)
            text = re.sub(r"(?i)\bcette\s+vid[eé]o\b", "ce cours", text)

        # 3. Remove oral parasite words
        parasites = PARASITE_PATTERNS_EN if language == "en" else PARASITE_PATTERNS_FR
        for pat in parasites:
            text = re.sub(pat, " ", text)

        # 3b. Clean residual call-to-action fragments
        residual_pat = (
            r"(?i)\b(?:laissez?|mettez?|cliquez?|abonnez?|n['’]h[eé]sitez?|t[eé]l[eé]chargez?)"
            r"\s+(?:un\s+pouce|la\s+cloche|le\s+lien|votre\s+avis)\b"
        )
        text = re.sub(residual_pat, " ", text)

        # 4. Unwrap LaTeX dollar delimiters & apply oral phonetic math replacements
        text = cls._strip_latex_delimiters_and_leftovers(text, language=language)
        replacements = (
            MATH_PHONETIC_REPLACEMENTS_EN if language == "en" else MATH_PHONETIC_REPLACEMENTS_FR
        )
        # Apply twice for nested \frac or wrapped expressions
        for _ in range(2):
            for pat, rep in replacements:
                text = re.sub(pat, rep, text)

        # 4b. Final sweep guaranteeing ZERO raw LaTeX/Markdown leaks
        text = cls._final_latex_sweep(text)

        # 5. Normalize punctuation spacing & collapse line wraps
        text = re.sub(r"\r\n?", "\n", text)
        # Preserve explicit paragraph breaks only if text is already nicely paragraphed;
        # otherwise collapse mid-sentence subtitle wraps into spaces.
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n+", " ", text).strip()
        text = re.sub(r"\s+([,.;:!?])", r"\1", text)
        text = re.sub(r"([.!?]){2,}", r"\1", text)
        text = re.sub(r",\s*,+", ",", text)
        text = re.sub(r"\s+", " ", text).strip()

        # 6. Punctuate and segment into grammatical sentences
        sentences = cls._restore_punctuation_and_sentences(text, language=language)
        if not sentences:
            return ""

        # 7. Optional word cap strictly on sentence boundaries (default None = keep full lesson)
        if max_words is not None and max_words > 0:
            accumulated: List[str] = []
            current_wc = 0
            for sent in sentences:
                sw = len(sent.split())
                if current_wc + sw > max_words and current_wc >= min(200, max_words // 2):
                    break
                accumulated.append(sent)
                current_wc += sw
            sentences = accumulated or sentences[:5]

        # 8. Optional light framing (off by default to preserve authentic teacher voice)
        if add_framing and course_title:
            if language == "en":
                if not any(g in sentences[0].lower() for g in ["hello", "welcome", "hi ", "today", "in this lesson"]):
                    sentences.insert(0, f"Hello! In this {level} lesson, we are going to study {course_title}.")
            else:
                if not any(g in sentences[0].lower() for g in ["bonjour", "bienvenue", "salut", "dans ce cours", "aujourd"]):
                    sentences.insert(0, f"Bonjour ! Dans ce cours de {level}, nous allons étudier {course_title}.")

        # 9. Group into natural pedagogical paragraphs
        result = cls._group_into_paragraphs(sentences, language=language)
        return result

    @classmethod
    def quality_audit(
        cls,
        text: str,
        language: str = "fr",
        min_words: int = 80,
    ) -> Dict[str, Any]:
        """Run strict quality checks on a cleaned pedagogical narration."""
        cleaned = (text or "").strip()
        words = cleaned.split()
        wc = len(words)
        paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]

        no_raw_latex = not bool(RAW_LATEX_DETECT_RE.search(cleaned))
        no_markdown = not bool(RAW_MARKDOWN_DETECT_RE.search(cleaned))
        no_creator_branding = not bool(CREATOR_DETECT_RE.search(cleaned))
        no_youtube_noise = not bool(YOUTUBE_NOISE_DETECT_RE.search(cleaned))
        min_word_count_ok = wc >= min_words
        has_paragraphs = len(paragraphs) >= 2 if wc >= 150 else len(paragraphs) >= 1

        checks = {
            "no_raw_latex": no_raw_latex,
            "no_markdown": no_markdown,
            "no_creator_branding": no_creator_branding,
            "no_youtube_noise": no_youtube_noise,
            "min_word_count_ok": min_word_count_ok,
            "has_paragraphs": has_paragraphs,
        }
        passed = all(checks.values())
        score = round(sum(1 for v in checks.values() if v) / len(checks), 3)
        return {
            **checks,
            "passed": passed,
            "score": score,
        }


if __name__ == "__main__":
    sample = (
        "[Musique] Bonjour à tous c'est Yvan Monka de m@ths-et-tiques ! "
        "Dans cette vidéo on résout l'équation $u_{n+1} = 0,5 u_n + 3$ avec $u_0 = 1$ et $\\frac{x^2 + 1}{2}$ et $\\vec{AB}$. "
        "Euh bon alors n'hésitez pas à vous abonner et activez la petite cloche ! "
        "Calculons $\\lim_{x \\to +\\infty} f(x)$ et $f'(x)$ avec **attention** au `code` et # Titre. "
        "Laissez un pouce bleu et téléchargez la fiche en description !"
    )
    cleaned = TranscriptSanitizer.sanitize(sample, "Suites récurrentes")
    audit = TranscriptSanitizer.quality_audit(cleaned, min_words=20)
    print("--- RAW ---")
    print(sample)
    print("\n--- SANITIZED ---")
    print(cleaned)
    print("\n--- AUDIT ---")
    print(audit)
