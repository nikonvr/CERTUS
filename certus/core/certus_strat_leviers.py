"""THE RATE AND MULTIPLE-TESTGLASS LEVERS -- one registry, and only one.

## WHY THIS FILE EXISTS

👤, 2026-08-22: *"improve strat with all the subtleties of rate and of the multiple testglass
for an ultra complete version"*.

📏 The audit of the same day found that production uses almost NONE of the accumulated
knowledge: `rate_by_swing` written, tested and **switched off**; `rate_tail_sweep` -- the very
one that makes `r75x2` manufacturable at 2 nm -- **switched off**; the multi-Rate tooled on
08-18 and **inert**. Everything is behind a flag set to `False`, and nothing in the interface
said so.

## 🔴 WHAT "ULTRA COMPLETE" CANNOT MEAN

**Switching everything on by default.** Each lever CHANGES THE SEARCH: activating them would
silently invalidate every comparison with the existing measurements -- and this repository
counts its measurements in days of computation. The dossier also wrote the acceptance
criteria IN ADVANCE for several of them; switching them on without applying those criteria
would waste them.

**Ultra complete therefore means: every lever REACHABLE, VISIBLE, and accompanied by what the
measurement says about it.** The user arms knowingly, or does not arm.

## 🔑 AND THIS REGISTRY IS THE SINGLE SOURCE

It is read by the interface (to build the panel) AND by the tests (which confront every
`defaut` declared here with the REAL value of the kernel). A default that changed in
`certus_strat_robustness.py` without changing here would **fail a test**: the interface
therefore cannot lie about what production does.

It is the same rule as the rest of the repository -- *one fact, one place* -- applied to
settings whose effect the user cannot check by eye.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: 🟢 backed by a measurement, arming it is defensible
VALIDE = "valide"
#: 🟠 backed by a measurement, but with a known caveat -- read `reserve` before arming
RESERVE = "reserve"
#: 🔵 written and tested, NEVER measured in production -- arming it opens a measurement
NON_MESURE = "non_mesure"
#: 🔒 last-resort tool: measured as HARMFUL outside its use case
DERNIER_RECOURS = "dernier_recours"


@dataclass(frozen=True)
class Levier:
    """A setting, its production value, and what the measurement says about it."""

    cle: str
    libelle: str
    #: The EFFECTIVE value in production. 🔴 Confronted with the kernel by a test.
    defaut: Any
    #: `bool`, `int`, `float` or `liste` (string separated by `;`).
    genre: str
    statut: str
    #: What the measurement establishes. One sentence, with its figures.
    mesure: str
    #: What must be known BEFORE arming. Empty if nothing.
    reserve: str = ""
    #: The acceptance criterion written in advance, when the dossier sets one.
    critere: str = ""
    famille: str = "rate"
    #: Kernel constants that no configuration can reach.
    constante: bool = False


#: 🔴 EVERY `defaut` BELOW IS CONFRONTED WITH THE KERNEL BY
#: `tests/unit/test_strat_leviers.py`. Do not change it without changing the kernel, and
#: vice versa.
LEVIERS: tuple[Levier, ...] = (
    # ---------------------------------------------------------------- RATE: the mechanism
    Levier(
        cle="allow_rate",
        libelle="Autoriser le Rate (temps x vitesse estimee)",
        defaut=True,
        genre="bool",
        statut=VALIDE,
        mesure="ON par defaut depuis le 2026-08-12, sur demande de 👤 : « add that rate is "
               "always allowed ». Chaque survivante est etendue en variantes portant une couche "
               "posee au temps, a la vitesse estimee sur les couches controlees optiquement, et le classement les compare COTE A COTE avec le pur optique.",
        reserve="En mode Rate il n'y a AUCUNE compensation d'erreur : l'ecart part en boucle "
                "ouverte vers la couche suivante. Une gagnante qui porte un Rate n'est pas la "
                "meme promesse pour l'atelier qu'une gagnante en pur optique.",
    ),
    # ---------------------------------------------------------------- RATE: the placement
    Levier(
        cle="rate_by_swing",
        libelle="Placer le Rate ou il est NECESSAIRE (swing faible)",
        defaut=True,
        genre="bool",
        statut=VALIDE,
        mesure="Contradiction C de l'audit : « le placement cherche ou le Rate COUTE le moins, "
               "jamais ou il est NECESSAIRE ». Le critere de besoin est `swing < SWING_MIN`. "
               "Ecrit et teste le 2026-08-19 ; les deux criteres se PARTAGENT le plafond, ils "
               "ne s'evincent pas.",
        reserve="🟢 ARME PAR DEFAUT LE 2026-08-22. C'est sur, parce qu'une variante Rate entre "
                "comme COUT et jamais comme COUPERET : elle S'AJOUTE a un classement qui "
                "contient deja le pur optique. Le seul canal de nuisance etait le plafond "
                "partage -- repare dans le meme commit. ⚠️ Le cout CPU, lui, n'est pas mesure : "
                "~65 000 evaluations TMM sur le 75c.",
        critere="Rejouer `75c a 1 nm` -- la cellule ou le Rate gagne deja -- et compter les "
                "deposables Rate. Le placement par besoin doit faire MIEUX QUE 10/12, sinon la "
                "frontiere de bloc suffisait.",
    ),
    Levier(
        cle="dynamics_threshold",
        libelle="Seuil de swing : sous lui, une couche a BESOIN du Rate",
        defaut=0.025,
        genre="float",
        statut=RESERVE,
        mesure="L'amplitude T_max - T_min pendant la croissance de la couche. 🔴 Ce n'est PAS "
               "un critere d'epaisseur -- une couche de 30 nm a faible contraste d'indice a "
               "une dynamique aussi pauvre qu'une ultrafine.",
        reserve="🔴 IL SERT A DEUX ETAGES A LA FOIS, et c'est delibere : la Phase A l'emploie "
                "pour FILTRER les longueurs d'onde candidates, le placement Rate pour designer "
                "les couches qui ont BESOIN du Rate. Le baisser elargit les deux ; "
                "l'augmenter les restreint tous les deux. Un reglage, deux effets -- ne pas "
                "l'ajuster pour le Rate sans regarder ce qu'il fait a la Phase A.",
    ),
    # ---------------------------------------------------------------- RATE: the caps
    Levier(
        cle="rate_max_variants_per_strategy",
        libelle="Variantes Rate par strategie",
        defaut=40,
        genre="int",
        statut=VALIDE,
        mesure="Contradiction A : le plafond cite « l'essai sur les 10 meilleures » et etend "
               "en fait TOUTES les strategies a 3 variantes -- donc ni l'un ni l'autre. Cout "
               "mesure : 12 923 variantes Rate produites, dont 20 deposables.",
        reserve="🟢 PORTE DE 3 A 40 LE 2026-08-22, avec `rate_variant_top_n = 50`. Les deux "
                "vont ENSEMBLE : 2 000 evaluations au lieu de 12 923, treize fois plus "
                "profondement par parent. Moins cher ET plus profond -- c'est ce qui fait de "
                "la place au critere par swing sans evincer les frontieres de bloc.",
    ),
    Levier(
        cle="rate_variant_top_n",
        libelle="Strategies recevant des variantes Rate (les mieux classees)",
        defaut=50,
        genre="int",
        statut=VALIDE,
        mesure="Reparation de la contradiction A, 2026-08-22. Le plafond citait « l'essai sur "
               "les 10 meilleures » et etendait en fait TOUTES les strategies -- donc ni la "
               "consigne, ni son contraire. On etend desormais PROFONDEMENT les meilleures au "
               "lieu de PLATEMENT toutes.",
        reserve="🔒 `0` retablit le comportement d'avant : toutes les strategies etendues.",
    ),
    Levier(
        cle="rate_max_layers_per_variant",
        libelle="Couches Rate par variante (multi-Rate)",
        defaut=1,
        genre="int",
        statut=NON_MESURE,
        mesure="Outille le 2026-08-18. A 1, c'est le chemin historique AU BIT PRES.",
        reserve="Au-dela de 1, le nombre de variantes explose combinatoirement. Jamais mesure "
                "en production.",
    ),
    # ---------------------------------------------------------------- RATE: the tail
    Levier(
        cle="rate_tail_sweep",
        libelle="Queue Rate (hybride optique-puis-Rate)",
        defaut=None,
        genre="liste",
        statut=RESERVE,
        mesure="🟢 §3bis : « l'hybride optique-puis-Rate rend le ×2 FABRICABLE a 2 nm ». La ou "
               "le pur optique rend 0 deposable a 100 % de plantage, la queue Rate en rend 3 a "
               "SEEL 0,6859. 📏 Cause univoque : 100 % des plantages sont « niveau d'arret hors "
               "d'atteinte », zero « comptage de points tournants » -- c'est la DERIVE "
               "ACCUMULEE. Franchir la zone en boucle ouverte l'evite.",
        reserve="🔴 C'EST UNE AFFAIRE DE 2 nm. A 1 nm, le pur optique la BAT. Et le SEEL "
                "obtenu (0,68-0,69) est +18 % au-dessus de la voie avec rampes.",
    ),
    Levier(
        cle="rate_tail_keep_optical",
        libelle="Queue Rate : couches de la queue gardees en optique (les N au swing le plus fort)",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="Regle d'exception de 👤 (2026-08-19) : « sauf les couches a bon signal qui restent en optique ». Dans chaque "
               "queue de `rate_tail_sweep`, les N couches de plus fort swing restent en optique et les autres passent en Rate ; "
               "a 0 la queue n'est pas touchee. Jamais mesure : aucun resultat dans docs/ETAT.md, "
               "docs/STRAT_Rate_suite_chantier.md ni reports/ (recherche du 2026-10-16), et tous les artefacts de reports/ qui "
               "portent la cle la montrent a 0.",
        reserve="N'agit que si `rate_tail_sweep` n'est pas vide ET si le placement par swing est disponible (`rate_by_swing` "
                "arme et son contexte construit) : sinon aucune couche n'est gardee, et l'etiquette de la variante porte "
                "quand meme `K<N>`. Se pose par la configuration JSON, sans widget. 🔴 Le 2026-08-19 (commit `788b6d70`) le "
                "mecanisme faisait PREDIRE qu'elle nuit -- rouvrir une couche optique au milieu de la queue reintroduit un point "
                "de plantage et reexpose tout l'aval, donc moins de deposables ou un SEEL pire : une prediction, pas une mesure.",
    ),
    # ---------------------------------------------------------------- RATE: the surgical sets
    Levier(
        cle="rate_layer_sets",
        libelle="Rate chirurgical : jeux de couches posees en Rate, une variante par strategie et par jeu",
        defaut=None,
        genre="liste",
        statut=RESERVE,
        mesure="📏 Essai E2 du rapport du 2026-10-12, r75x0.5, graine 101, `03990e9a`, `rate_by_swing` et secours eteints : "
               "les jeux {22, 25, 28} puis +46, +51, +62, +69 et 72 (indices) ne rendent AUCUN plan deposable sur 4 614 ; "
               "plantage minimal 52,0 % pour ces jeux (47,0 % toutes familles confondues). Le rapport en conclut que les couches "
               "critiques d'un plan optique pur ne designent pas ou poser le Rate : une fois les premieres en Rate, ce sont "
               "d'autres couches qui cedent.",
        reserve="Un seul essai : un composant, une graine, sans le placement par swing ni le secours Rate que la production "
                "arme par defaut ; il ne dit rien de la production actuelle ni d'un autre composant, et aucune autre mesure "
                "ne figure dans docs/ETAT.md, docs/STRAT_Rate_suite_chantier.md ni reports/ (recherche du 2026-10-16). Cout : "
                "une variante par strategie ET par jeu, hors du plafond `rate_max_variants_per_strategy` et de "
                "`rate_variant_top_n`. Se pose par la configuration JSON, sans widget : les jeux separes par `;`, les couches "
                "d'un jeu par `-`, indices depuis 0 (`22-25-28;22-25-28-46`). Vide, la recherche est inchangee.",
    ),
    # ---------------------------------------------------------------- RATE: the rescue
    Levier(
        cle="rate_rescue",
        libelle="Secours Rate : poser en Rate la queue des plans qui ne se terminent pas",
        defaut=True,
        genre="bool",
        statut=RESERVE,
        mesure="👤 2026-10-12 : « le rate doit etre integre a chaque design, quel que soit le filtre, et encore plus "
               "quand on retrouve peu de strategies deposables ; r75x0.5 est un bon test, on doit finir par trouver des "
               "strategies, quitte a tout finir au rate ». Pour les plans que la porte de plantage rejette, cherche la "
               "couche ou le controle optique cede, pose tout en Rate de la jusqu'au bout, puis depuis des coupures plus "
               "precoces jusqu'a la couche 2 : un plan qui se termine existe toujours. 📏 r75x0.5, graine 101, avec les "
               "queues de rate_tail_sweep : 0 plan sur 2 897 se termine avec UNE couche Rate par variante, 522 sur 547 avec "
               "des queues des couches 16 a 28 (meilleur SEEL 0,555 nm), 2 272 sur 2 272 des couches 2 a 14 (de 0,767 nm, "
               "tout en Rate sauf les couches 0 et 1, a 0,563 nm).",
        reserve="Rate n'a AUCUNE compensation d'erreur : un plan qui pose 59 couches en Rate promet moins a l'atelier "
                "qu'un plan optique, et le classement le compare a eux sur le seul SEEL. Cout en calcul : jusqu'a 240 "
                "evaluations par passe quand rien ne se termine. `false` retablit le chemin d'avant, au bit.",
    ),
    Levier(
        cle="rate_rescue_few",
        libelle="Secours Rate : sous ce nombre de plans deposables dans la passe, a pleine force",
        defaut=10,
        genre="int",
        statut=RESERVE,
        mesure="Sous le seuil le secours essaie 30 plans x 8 coupures ; au-dessus, 3 plans x 2 coupures (la couche ou "
               "le controle cede, et la couche 2). Le seuil compte les plans deposables d'UNE passe, c'est-a-dire d'un "
               "nombre de blocs, pas ceux de la campagne.",
        reserve="Le nombre de plans deposables d'une passe depend de sa taille : 10 est un reglage de depart, pas une "
                "mesure. Monter le seuil donne plus de queues Rate aux composants qui ont deja des plans deposables.",
    ),
    Levier(
        cle="rate_rescue_hard",
        libelle="Secours Rate : poser en Rate les seules couches ou les tirages plantent d'abord, par tours",
        defaut=False,
        genre="bool",
        statut=RESERVE,
        mesure="📏 r75x0.5, graine 101, `dbf8025f`, rapport du 2026-10-12, `rate_rescue_hard=true` et rien d'autre de change : "
               "410 plans « couches difficiles » evalues, 35 deposables (8,5 %), contre 2 680 deposables sur 3 467 queues (77 %) ; "
               "liste finale de 3 701 a 3 760 plans, tous deposables ; meilleur SEEL 0,4981 nm avant et apres, le meme plan "
               "(ELITE, 12 blocs, Rate des indices 17 a 74).",
        reserve="Une graine, un composant, et aucun gain sur le meilleur. Au 2026-10-16 l'application ne le transmet pas "
                "(`collect_params` ne le lit pas) : il se pose par `CERTUS_PROBE_OVERRIDES`. Cout : jusqu'a 10 plans sur 8 tours "
                "quand aucun plan ne se termine, 1 plan sur 2 tours a `rate_rescue_few` plans deposables ou plus, jusqu'a 4 couches "
                "ajoutees par tour ; il suppose `rate_rescue` et `allow_rate` armes. `false` retablit le chemin d'avant.",
    ),
    # ---------------------------------------------------------------- RATE: the Rate layers, moved by ELITE
    Levier(
        cle="elite_optical_parents",
        libelle="ELITE : nombre minimal de parents optiques purs",
        defaut=0,
        genre="int",
        statut=RESERVE,
        mesure="A4 (2026-10-22, reports/ANALYSE_claude_2026-10-22), modele d'arret par defaut, 48c graine 42 et r75x0.5 graine 101 : "
               "aucun plan optique pur obtenu, parents du quota tous en plantage (>= 42 %), 6 a 23 % de candidats ELITE en moins ; "
               "a 4, gagnant r75x0.5 moins bon de 2,7 % sur tirages neufs.",
        reserve="0 conserve le chemin historique. Les parents reserves passent en tete ; quota borne par "
                "les parents optiques disponibles. Le total depasse elite_parent_top_k si le quota l'exige.",
    ),
    Levier(
        cle="elite_rate_moves",
        libelle="ELITE deplace les couches Rate de ses parents (optique, paquet de Rate, optique a une autre longueur d'onde)",
        defaut=True,
        genre="bool",
        statut=RESERVE,
        mesure="👤 2026-10-12 : « l'experience empirique montre qu'il y a des fois de bonnes strategies avec des paquets d'optique "
               "a une longueur d'onde puis un paquet de rate puis re un paquet d'optique a une autre longueur d'onde » -- et « est-ce "
               "que tu autorises apres le rate a reprendre en optique ? C'est important ». Le noyau l'autorise ; la recherche ne le "
               "proposait pas (les plans deposables avec de l'optique apres du Rate n'avaient que deux paquets de Rate). 📏 Arme, "
               "`cea0db66` et `5da02db9` : r75x0.5 (graines 42 / 101 / 202) 0,5031 / 0,4981 / 0,5000 -> 0,4347 / 0,3967 / 0,3967 nm (le "
               "meilleur plan des graines 101 et 202 alterne trois paquets de Rate et deux fenetres d'optique de deux couches, la "
               "premiere a 451 nm), juge de paix 0,1849 -> 0,1721 nm, r75x2 (graines 101 / 42) 0,5406 / 0,5678 -> 0,5358 / 0,5477 nm ; "
               "toutes les listes deposables.",
        reserve="Le modele de Rate n'a ni derive de la source ni bruit propre de la vitesse : ces gains sont ceux du modele. Une a "
                "trois graines par composant. Cout : jusqu'a `elite_rate_max_candidates` candidats de plus par tour d'ELITE. `false` "
                "retablit le chemin d'avant, au bit ; `allow_rate = 0` l'eteint aussi.",
    ),
    Levier(
        cle="elite_rate_max_candidates",
        libelle="ELITE : candidats de plus par tour pour les couches Rate",
        defaut=120,
        genre="int",
        statut=RESERVE,
        mesure="120, comme les candidats sur les longueurs d'onde ; les parents se les partagent un mouvement chacun, les plus "
               "proches d'abord (une couche de plus ou de moins au bout d'un paquet, un trou d'optique referme, une fenetre "
               "d'optique ouverte dans un paquet de Rate, un paquet de Rate pose dans l'optique).",
        reserve="Jamais balaye : 120 est un reglage de depart.",
    ),
    Levier(
        cle="elite_rate_balanced_moves",
        libelle="ELITE : repartit les mouvements Rate entre familles, largeurs et positions (au meme plafond)",
        defaut=False,
        genre="bool",
        statut=RESERVE,
        mesure="A/B du 2026-10-13, r75x0.5 deep graine 101, defauts de production et 120 candidats Rate par tour : SEEL 0,396715 nm "
               "(ordre historique, 4069 plans deposables) contre 0,479488 nm (familles reparties, 3777 plans), soit +20,86 % ; "
               "c'est le seul essai, et il est defavorable.",
        reserve="Un composant, une graine : ni generalisation ni activation par defaut. `false` conserve l'ordre historique "
                "des candidats.",
    ),
    Levier(
        cle="elite_rate_joint_candidates",
        libelle="ELITE : budget experimental de fenetres optiques et longueurs d'onde conjointes",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="Prototype R3_h03, r75x0.5 deep graine101 : voisinage conjoint de480 propositions, largeurs1..7 et lambda fine, "
               "puis raffinement final ; gain frais moyen5,2130% sur trois groupes contre sa recherche propre. La voie integree reste a mesurer.",
        reserve="Budget supplementaire par tour, borne a480 ; zero conserve le generateur historique. Les largeurs et lambda seules "
                "n'ont pas gagne dans les deux premieres paires. Pas de generalisation ni d'activation par defaut.",
    ),
    Levier(
        cle="rate_post_refinement",
        libelle="Rate : raffinement experimental final des parents issus de la seule recherche native",
        defaut=False,
        genre="bool",
        statut=NON_MESURE,
        mesure="Prototype automatique R3_h03 :0,3431123800nm contre0,3600987135nm, puis3/3 groupes frais favorables, gain moyen5,2130%. "
               "Le meilleur plan local0,3345159946nm reste devant ; l'integration et les autres graines ne sont pas encore validees.",
        reserve="Cout supplementaire : deux passes au plus, faisceau2,600propositions au total,300par passe et consensus complet. "
                "Aucune ancre historique injectee comme parent. False conserve la finalisation historique ; allow_rate=0 l'eteint aussi. "
                "Les prerequis du consensus (actif, consensus_top_k >= 9, au moins 2 graines) sont verifies au demarrage : sinon la "
                "campagne s'arrete avant la recherche.",
    ),
    Levier(
        cle="strat_local_search",
        libelle="Recherche locale finale conjointe (mode Rate/optique, longueur d'onde), couche par couche",
        defaut=True,
        genre="bool",
        statut=RESERVE,
        mesure="Banc deep graine 77, etage arme dans STRAT (reports/STRAT_r75_leviers_bonne_mere_2026-10-20) : SEEL 0,2515 -> 0,2080 nm "
               "(75c), 0,4363 -> 0,3561 nm (r75x0.5), 0,5441 -> 0,5032 nm (r75x2), 0 arret ; la part de l'erreur d'indice est divisee par 2,3 a 4,5.",
        reserve="Cherche et controle sous une incertitude d'indice de +-0,010 (deux fois la nominale, decision du 2026-10-20 : les plans cherches a +-0,005 s'arretent a +-0,010). Une seule graine de banc ; cout environ 20 min de plus sur 16 coeurs (deux passes, 2 300 a 3 900 evaluations de 300 tirages). "
                "Le plan n'est garde que s'il gagne sur deux graines fraiches de 1 000 tirages sans arret ajoute ; sinon le gagnant reste inchange.",
    ),
    Levier(
        cle="strat_local_search_guard",
        libelle="Recherche locale : controle aussi au corridor d'indice configure",
        defaut=True,
        genre="bool",
        statut=RESERVE,
        mesure="Analyse du 2026-10-22 (reports/ANALYSE_claude_2026-10-22) : r75x2 graine 101, le plan accepte a +-0,010 "
               "perdait 10,7 % de SEEL a +-0,005, invisible au controle. Armee sur les dix bancs A14/A10 (reports/STRAT_garde_2026-10-22) : ce cas passe a -11,1 %, "
               "les neuf autres sont inchanges.",
        reserve="Exige en plus, sous le corridor configure, pas plus d'arrets et un P95 non superieur au depart ; "
                "double les evaluations du controle. Une graine de banc par cas. `false` retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_index_share_top_k",
        libelle="Part d'indice : calculee pour les K meilleures strategies (0 = non calculee)",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="A11 (2026-10-23) : 1 - RMSE2(corridor nul) / RMSE2(corridor configure), meme plan, memes tirages, bruit nominal ; "
               "colonne Index share % du tableau et des exports.",
        reserve="Coute deux evaluations de robustness_num_runs tirages par strategie ; ne change ni le classement ni les plans.",
    ),
    Levier(
        cle="strat_local_search_index_guided_layers",
        libelle="Recherche locale : passe guidee par l'indice, nombre de couches les plus sensibles (0 = sans)",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="A12 (2026-10-23) : groupes de couches voisines deplaces ensemble a partir des couches qui transmettent le plus "
               "l'erreur d'indice (A11) ; mesure contre l'etage actuel a venir.",
        reserve="Ajoute des evaluations a l'etage ; meme regle d'acceptation que les mouvements d'une couche. 0 retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_local_search_index_guided_group",
        libelle="Recherche locale : taille maximale des groupes de la passe guidee (0 = 3)",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="Sans effet tant que strat_local_search_index_guided_layers vaut 0 ; 0 veut dire des paires et des triplets (A12).",
        reserve="Plus il est grand, plus la passe coute d'evaluations.",
    ),
    Levier(
        cle="strat_local_search_presel_runs",
        libelle="Recherche locale : nombre de tirages de la preselection des candidats (0 = sans preselection)",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="A13, profil du 2026-10-23 : 96 % du temps de l'etage dans deux noyaux compiles ; seule la recherche peut couter moins.",
        reserve="Chaque candidat d'une couche est d'abord classe sur ce nombre de tirages ; les meilleurs passent seuls a 300 tirages "
                "et a la regle habituelle. 0 retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_local_search_presel_keep",
        libelle="Recherche locale : candidats gardes par couche apres la preselection",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="Sans effet tant que strat_local_search_presel_runs vaut 0 ; 0 veut dire 3 candidats gardes par couche (A13, 2026-10-23).",
        reserve="Plus il est petit, plus l'etage est rapide et plus le risque d'ecarter le bon candidat grandit.",
    ),
    Levier(
        cle="strat_local_search_fresh_id",
        libelle="Recherche locale : identifiant neuf pour le plan affine",
        defaut=True,
        genre="bool",
        statut=VALIDE,
        mesure="Analyse du 2026-10-22 : sans lui, la ligne LOCAL_SEARCH garde l'identifiant de son parent (8 bancs acceptes sur 8). "
               "Actif par defaut depuis le 2026-11-19 (decision de l'utilisateur, exception C1 dans docs/ETAT.md section 3).",
        reserve="Change l'identifiant exporte du plan affine (le parent est garde dans `parent_strategy_id`) et controle "
                "l'unicite sur toute la liste. `false` retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_local_search_rounds",
        libelle="Recherche locale : nombre de tours, chacun repartant du plan accepte par le precedent (1 = une seule recherche)",
        defaut=1,
        genre="int",
        statut=RESERVE,
        mesure="2026-11-10, dichroique 48 couches, graine 42 : les tours 2 et 3 sont gardes, le tour 4 est refuse ; sur 4 000 "
               "tirages jamais vus par niveau, SEEL a +-0,005 de 0,1556 a 0,1506 nm (z apparie -4,7), aucun arret sur 12 000 "
               "(reports/AUDIT_STRAT_top8_apparie_2026-11-10).",
        reserve="Un seul composant et une seule graine mesures. Chaque tour coute environ neuf minutes et decale ses graines de "
                "recherche, de controle et de confirmation ; la chaine s'arrete au premier tour refuse. 1 retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_local_search_check_seeds",
        libelle="Recherche locale : graines fraiches du controle d'acceptation (2 = le controle d'avant)",
        defaut=2,
        genre="int",
        statut=RESERVE,
        mesure="Chantier 7 (2026-11-20) : sur deux graines, le verdict a bascule d'une version du code a l'autre et a deplace "
               "seul les reperes 35c et 36c de -29 % et +12 % (reports/nuit_2026-11-19/bilan_6_ecarts_35c_36c.md). A 6 graines "
               "(graine 42) : verdict du plan final inchange, repli du 36c refuse, RESULT +13 % (reports/chantier07_2026-11-20).",
        reserve="Au-dela de 2, non mesure. Chaque graine ajoute check_runs tirages pour chaque plan juge, repli compris ; "
                "2 retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_local_search_span_nm",
        libelle="Recherche locale : deplacement maximal d'une couche optique, en nm (0 = toute la grille de controle)",
        defaut=0.0,
        genre="float",
        statut=VALIDE,
        mesure="2026-12-23, passe-bande 36c : a +-60 nm le resultat dependait du nombre de couches Rate du depart (P95 0.026 a "
               "0.058 sous 10 couches Rate, 0.0125 a 0.029 au-dela de 23). Toute la grille : P95 0.0416 -> 0.0176, 0.0375 -> "
               "0.0126, 0.0222 -> 0.0126 sur les graines 42, 202, 101 (validation_strat_2026-12-23/effet).",
        reserve="Environ deux fois plus d'evaluations quand le depart porte peu de couches Rate. 60 retablit le chemin d'avant.",
    ),
    Levier(
        cle="strat_local_search_accept_stops",
        libelle="Recherche locale : accepter un faible taux d'arrets (libre a 1 %, penalise jusqu'a 5 %, interdit au-dela)",
        defaut=True,
        genre="bool",
        statut=VALIDE,
        mesure="👤 2026-12-23 : « j'accepte un faible taux d'echecs ». Sur le passe-bande 36c, la regle « pas un arret de plus » "
               "refusait les trois plans de la grille entiere pour 6 a 12 arrets sur 6 000 tirages.",
        reserve="La penalite (+25 % sur le score a 5 % d'arrets) est un choix, pas une mesure. False retablit le chemin d'avant.",
    ),
    # ---------------------------------------------------------------- RATE: the constants
    Levier(
        cle="RATE_MIN_LAYER",
        libelle="Premiere couche ou le Rate est permis",
        defaut=2,
        genre="int",
        statut=VALIDE,
        mesure="👤 2026-08-19 : « rate est interdit sur les 2 premieres couches, mais "
               "absolument pas la derniere ». 🔑 La borne a une RAISON PHYSIQUE et elle donne "
               "exactement 2 : le facteur de rate se calcule sur les couches de MEME PARITE "
               "deposees avant ; pour i = 0 et 1 cette boucle est vide, `n_ref = 0`.",
        reserve="🔴 Avant la correction, le noyau retombait SILENCIEUSEMENT sur POEM : une "
                "variante etiquetee `RATE_L1` simulait du POEM pur. Deux resultats portaient "
                "une etiquette qui mentait sur ce qui avait tourne.",
        constante=True,
    ),
    Levier(
        cle="RATE_MIN_LAYERS_PER_BLOCK",
        libelle="Couches par bloc minimales pour offrir le Rate",
        defaut=3.0,
        genre="float",
        statut=RESERVE,
        mesure="Contradiction B : rend ZERO candidate aux strategies dont les blocs font moins "
               "de 3 couches. Une strategie qui surveille COUCHE PAR COUCHE n'a donc jamais eu "
               "une seule variante Rate.",
        reserve="🔴 Or §24-40 a mesure que le monitoring couche par couche GAGNE sur 2 graines "
                "sur 5. Le regime que la mesure designe comme gagnant est celui dont le Rate "
                "est exclu par construction. ⚠️ La raison de l'exclusion est bonne et il ne faut "
                "pas la perdre : sur 48 blocs chaque couche est une frontiere, et la selection "
                "degenere en balayage exhaustif -- cout Monte-Carlo x6.",
        constante=True,
    ),
    # ---------------------------------------------------------------- RATE: the operator's rules
    Levier(
        cle="rate_min_layer",
        libelle="Regle d'operateur : premiere couche (indice depuis 0) qui peut etre posee en Rate",
        defaut=0,
        genre="int",
        statut=NON_MESURE,
        mesure="Regle de 👤 pour Bonne Mere 90 couches (2026-10-24) : pas de Rate avant la couche 10, soit 9 ici. Le plan fait "
               "a la main sous les trois regles rend SEEL 0,2608 nm au holdout contre 0,2046 nm pour le plan libre "
               "(reports/BONNE_MERE_strat_90c_2026-10-23). STRAT natif avec la regle : a mesurer.",
        reserve="Appliquee a tout plan evalue (certus_strat_rate_rules) : une couche Rate interdite est posee en optique a la "
                "lambda de son bloc, puis la recherche locale balaie toute la grille de cette couche. 0 = pas de regle. Se pose "
                "par la configuration JSON, sans widget.",
    ),
    Levier(
        cle="rate_max_optical_thickness_nm",
        libelle="Regle d'operateur : Rate seulement si l'epaisseur optique n(l0).d est au plus cette valeur (nm)",
        defaut=0,
        genre="float",
        statut=NON_MESURE,
        mesure="Regle du plan saphir retenu de Bonne Mere (OT <= 50 nm, 2026-10-19), reprise par 👤 pour les 90 couches. "
               "n(l0).d = multiplicateur . l0 / 4. STRAT natif avec la regle : a mesurer.",
        reserve="0 = pas de regle. Meme mecanisme que `rate_min_layer`. Se pose par la configuration JSON, sans widget.",
    ),
    Levier(
        cle="rate_max_physical_thickness_nm",
        libelle="Regle d'operateur : Rate seulement si l'epaisseur physique d est au plus cette valeur (nm)",
        defaut=0,
        genre="float",
        statut=NON_MESURE,
        mesure="Regle physique TOMS/HELIOS pour limiter Rate aux couches fines (ex. <= 15 nm sur MD498), en complement de "
               "`rate_max_optical_thickness_nm`. STRAT natif avec la regle : a mesurer.",
        reserve="0 = pas de regle (defaut C1). Exige `p_thick_nominal` dans params. Se pose par la configuration JSON.",
    ),
    Levier(
        cle="rate_require_preceding_optical",
        libelle="Garde-fou TOMS : exiger au moins une couche optique prealable du meme materiau avant Rate",
        defaut=False,
        genre="bool",
        statut=NON_MESURE,
        mesure="Exigence formelle de Buhler TOMS v1.9.10 (erreur NoPrecedingStepsForAverageRateCalculation) verifiee sur "
               "MD498 et LeyboldProcess.xsd : la moyenne PLC RateContol requiert au moins 1 couche optique precedente du materiau.",
        reserve="False = comportement C1 historique ; True = obligatoire pour toute recette exportee en .LPR sous TOMS.",
    ),
    Levier(
        cle="rate_max_fraction",
        libelle="Regle d'operateur : part maximale des couches posees en Rate",
        defaut=0,
        genre="float",
        statut=NON_MESURE,
        mesure="Demande de 👤 (2026-10-24) : 75 % des couches en optique, soit 0,25 ici. STRAT natif avec la regle : a mesurer.",
        reserve="0 ou >= 1 = pas de regle. Au-dela de la part, les couches Rate les plus epaisses passent en optique d'abord. "
                "Se pose par la configuration JSON, sans widget.",
    ),
    Levier(
        cle="rate_rules_final_only",
        libelle="Regles d'operateur appliquees seulement a la recherche locale finale (comme le plan fait a la main)",
        defaut=False,
        genre="bool",
        statut=NON_MESURE,
        mesure="Methode du plan Bonne Mere 90 couches fait a la main (2026-10-24, SEEL 0,2608 nm) : recherche libre, puis chaque "
               "couche Rate interdite du gagnant passe en optique a sa meilleure lambda, depuis le substrat, puis affinage sous "
               "les regles. STRAT natif ainsi : a mesurer.",
        reserve="Sans effet si aucune regle n'est posee. Exige `strat_local_search` : sans l'etape, le gagnant garde ses "
                "couches Rate interdites. Le reste du classement final n'est pas soumis aux regles.",
    ),
    # ---------------------------------------------------------------- MULTI-TEMOIN
    Levier(
        cle="witness_reset_layers",
        libelle="Couches ou un verre temoin NEUF entre",
        defaut=None,
        genre="liste",
        statut=DERNIER_RECOURS,
        mesure="🔒 OUTIL DE FAISABILITE, JAMAIS D'OPTIMISATION. Controle negatif passe sur "
               "TROIS composants monitorables : 48c +73 a +89 % (11/11 partitions), 35c +10 a "
               "+98 % (12/12), 75c aleatoire +110 % (0,272 -> 0,571 nm). AUCUNE partition ne "
               "gagne, meme par chance. Il RETIRE de la compensation sans rien restaurer.",
        reserve="🔴 A n'armer que si AUCUNE realisation ne trouve -- et le verdict se prend "
                "APRES le multiseed, jamais avant. Sur `r75x2`, quatre graines rendaient zero "
                "avant que la 404 n'en trouve 372 : l'armer alors aurait degrade de ~110 % un "
                "composant qui n'avait aucun probleme. ⚠️ OU COUPER N'EST PAS MESURE. Cette "
                "reserve annoncait « ou couper importe peu, l'optimum est PLAT » jusqu'au "
                "2026-08-23 : l'etendue de +14,4 % citee porte sur le SEEL de partitions DEJA "
                "DEPOSABLES (`classer_partitions.py:178` ecarte celles qui plantent avant de "
                "calculer la RMSE). Elle ne dit donc rien du choix d'une coupure quand le "
                "critere est le PLANTAGE. La partition reguliere est un defaut, pas un optimum.",
        famille="temoin",
    ),
)

#: Index by key, for one-off lookups.
PAR_CLE: dict[str, Levier] = {lv.cle: lv for lv in LEVIERS}

#: The short labels of the statuses, for the interface.
LIBELLE_STATUT: dict[str, str] = {
    VALIDE: "🟢 valide",
    RESERVE: "🟠 mesure, avec reserve",
    NON_MESURE: "🔵 jamais mesure en production",
    DERNIER_RECOURS: "🔒 dernier recours -- nuisible hors de son cas",
}


def leviers_de(famille: str) -> tuple[Levier, ...]:
    return tuple(lv for lv in LEVIERS if lv.famille == famille)


def surcharges_non_defaut(valeurs: dict[str, Any]) -> dict[str, Any]:
    """What departs from production, and nothing else.

    🔑 Used to build `CERTUS_PROBE_OVERRIDES`: a lever left at its default must NOT enter
    the override, otherwise the artefact would carry a label and believe itself different
    from a nominal run -- while being its twin. This repository has already lost
    measurements to indistinguishable artefacts.
    """
    out: dict[str, Any] = {}
    for cle, val in valeurs.items():
        lv = PAR_CLE.get(cle)
        if lv is None or lv.constante:
            continue
        if val in (None, "", []) and lv.defaut in (None, "", []):
            continue
        if val != lv.defaut:
            out[cle] = val
    return out


__all__ = [
    "DERNIER_RECOURS",
    "LEVIERS",
    "LIBELLE_STATUT",
    "NON_MESURE",
    "PAR_CLE",
    "RESERVE",
    "VALIDE",
    "Levier",
    "leviers_de",
    "surcharges_non_defaut",
]
