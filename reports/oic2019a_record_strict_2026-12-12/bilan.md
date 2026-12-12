# OIC 2019 problème A — plancher du peigne et record strict — 2026-12-11/12

Demandé par 👤. Problème A : 518–582 nm (64 nm), 45°, F/E/H = 1,38/1,65/2,35, verre 1,52. `w` = maximum, sur
64 001 points, des erreurs normalisées Rs, Rp, Rs−Rp, Δφr, Δφt ; succès si `w < 1`. Score concours = plus large bande
centrée sans échantillon fautif (`benchmark.score(n, d, 1, steps_per_nm=1000)`).

Deux régimes :

- **strict** : toutes les couches ≥ 5,001 nm ;
- **peigne strict, cœur libre** (règle 👤 du 11/12) : 5,001 nm sur les 43 couches du peigne E(FE)* seulement.

Provenance des chiffres :

- **vérifié** : récursion de Fresnel indépendante `benchmark.independent_spectrum` (64 001 points) et score concours,
  par `verifier_ext.py` ; sortie brute dans [`verification.txt`](verification.txt) ;
- **interne** : noyau des scripts (`optique.py`), sur la bande visée, relevé dans leurs journaux.

## 0. Synthèse

| régime | meilleure bande | design | provenance |
|---|---:|---|---|
| strict | **63,780 nm** (inchangé) | `GE64_R2/c21_cible/C21_PALIERS_PASS_b63p780.json`, 165 c. | vérifié |
| peigne ≥ 5,001, cœur libre | **63,900 nm** | [`designs/bande_p1_63.900.json`](designs/bande_p1_63.900.json), 214 couches de cœur < 5,001 | vérifié |
| peigne ≥ 4,6, cœur libre | 64,000 nm, w 0,999948 | [`designs/PASS_4.6h.json`](designs/PASS_4.6h.json) | vérifié |
| peigne ≥ 4,75, cœur libre | 64,000 nm, w 0,999945 | fichier de ChatGPT (`test_trub_20261212/peigne64/diagnostic_64`) | vérifié le 12/12 (journal) |

- Le record strict n'est pas battu : toutes les méthodes locales échouent (§5).
- 64 nm ne passe qu'avec un peigne sous 5,001 nm : plus haut plancher qui passe 4,6 nm (nos scripts) et 4,75 nm
  (minimax de ChatGPT).
- La synthèse complexe du cœur réduit les couches fines sans perdre la bande : 225 → 121 à 64 nm, 194 → 59 à
  63,80 nm (§4).
- Deux verrous (§6) : les miroirs F du peigne veulent ~4,4 nm ; les nanostratifications H/F et H/E du cœur coûtent
  chacune 1,5 à 3,2e-3 de `w` à convertir.

## 1. Mérite wssmax à exposant q (11/12)

`wssmax_q16` (grille fixe de 1000 points, q = 16) : bon en exploration, lent en finition.

| essai (départ DEEP c44, 203 c.) | w |
|---|---:|
| q = 2 | 1,0269067 |
| montée q 2 → 16 | 1,0047361 |
| q = 16 profond | 1,0039457 |
| références : minimax LSE / hybride | 1,0040815 / 1,0039591 |

Plancher global sur poolB_1723 (q16 en continuation, interne) : 1,25 nm 0,99912 ; 1,30 1,00035 ; 1,5 1,00685 ;
2 1,0355 ; 3 1,1295 ; 4 1,2650 ; 5,01 1,4953. Nuit 11→12 (moteur DEEP q16, superviseur) : meilleur `w` à peigne
5,001 = 1,0025978 (interne), gain ~2e-5/h.

## 2. Plancher du peigne (12/12)

Départ : élite de la nuit (434 c., w 1,0026255), polissage q16 à plancher de peigne abaissé, cœur ≥ 0 (interne).

| plancher | w | note |
|---|---:|---|
| 2, 3, 4 nm | 0,99973 / 0,99972 / 0,99974 | convergent vers un peigne min ~4,39 nm (plancher inactif) |
| 4,5 nm | 0,9994576 | |
| **4,6 nm** | **0,9999484** | plus haut plancher qui passe ; DEEP_4.6 : 0,9999568 |
| 4,65 / 4,7 / 4,75 / 4,9 nm | 1,0002095 / 1,0003571 / 1,00062 / 1,0016 | plateaux |

Minimax épigraphe (programme linéaire de ChatGPT porté dans `minimax.py`, vérifié) : peigne 4,65 → 0,999467 ;
4,75 → 0,999945 ; 4,9 → 1,000963 ; 5,001 → 1,001892 (= P1). Le minimax gagne ~7e-4 là où q16 cale.

## 3. Restructurer le peigne : échec

| essai | meilleur w (64 nm) |
|---|---:|
| triplets F(5,001)-E-F(5,001) à la place des F minces, poli q16 (C33/C34) | 1,0169 (plateau) ; minimax 1,014669 |
| un miroir → [EFE] / triplet / quintuplet en synthèse complexe (F27) | 1,0285 / 1,0616 / 1,1638 |
| 13 miroirs remontés à 5,001 + minimax 12 tours (`peigne_cplx.py`) | 1,005597 |
| sites F19, F3, F11 : scissions / fusions / ordres ±demi-onde (`peigne_site.py`) | scissions 1,027–1,09 ; fusions 1,12–1,23 ; témoin 1,0026 |

Le peigne amplifie toute erreur de miroir : aucune architecture ne fait mieux que le miroir F mince.

## 4. Synthèse complexe du cœur (`coeur_cplx.py`)

Chaque amas de couches fines est remplacé par une séquence stricte ajustée sur ses amplitudes complexes r, t (s et p,
65 longueurs d'onde), puis minimax local ; refusé si `w` monte de plus de 3e-4 ; option `reparer=N` (N tours de minimax
global avant décision).

| départ | bande | couches de cœur < 5,001 | w | provenance |
|---|---:|---|---:|---|
| PASS_4 (peigne min 4,39) | 64,00 | 225 → **121** | 0,999371551, score 64,000 | vérifié |
| P1 (peigne 5,001) | 64,00 | 194 → 118 → 101 → 77 | 1,002419 → 1,002800 → 1,003029 | vérifié (118), interne |
| P1, conversion forcée (tol 1) | 64,00 | 0 (171 c.) | 1,020824 ; poli à 63,80 : 1,009144 (score 0,84 nm) | interne |
| P1 | 63,80 | 194 → **59** | 0,998439, score 63,800 | vérifié |

Les 59 restantes sont des nanostratifications H/F ou H/E entre H épaisses, en zone de champ fort. Chaque conversion
coûte +1,5e-3 à +3,2e-3 même après 10 tours de minimax global ; marge à 63,80 : 1,6e-3 → bloqué.

## 5. Bande et record strict

Minimax 10 tours par bande, homotopie (`bande.py`, w interne sur la bande) :

| bande (nm) | 63,80 | 63,85 | 63,90 | 63,95 | 64,00 |
|---|---:|---:|---:|---:|---:|
| P1 (peigne 5,001, cœur libre) | 0,996779 | 0,997745 | **0,998875** | 1,000246 | 1,001892 |
| P1 converti à 77 fines | 0,997998 | 0,998983 | 1,000105 | | |
| record strict (165 c.) | | 1,003125 | 1,006273 | 1,009931 | 1,014011 |

Le record strict est à sa limite (63,78 : 0,999957 ; pente ~0,064 de w par nm). Tentatives pour le dépasser
(toutes couches ≥ 5,001, bande 63,80) :

| méthode | w à 63,80 |
|---|---:|
| record, polissage profond q16 5000 it + minimax (`polir_strict.py`) | 1,000670 (plateau, gain 1e-8 au tour 3) |
| insertions de couches 5,001 / 8 nm dans le cœur, 4 lots (`insertion_stricte.py`) | 1,0026 / 1,0041 / 1,0032 / 1,0032 contre 1,000765 au départ |
| P1 converti de force, polissage profond | 1,009144 |
| P1 converti à 63,80 | bloqué à 59 fines (§4) |

## 6. Diagnostic : deux verrous

1. **Peigne** : un F de 5 nm dans E est déjà le miroir le plus faible possible ; les designs veulent ~4,4 nm.
   Entre 4,75 et 5,001 nm, chaque 0,1 nm de plancher coûte ~8e-4 de w (minimax).
2. **Cœur** : les amas durs (H/F, H/E) jouent le rôle d'un indice intermédiaire continu. Aucune séquence stricte
   courte ne les reproduit à moins de 1,5e-3.

## 7. Troisième indice (question de 👤)

- Premier ordre : le générateur s est linéaire en ε ; le générateur p contient ε et 1/ε. Les mélanges fins couvrent
  l'enveloppe convexe des points (ε, 1/ε).
- À incidence normale, 1/ε disparaît : deux matériaux suffisent (principe de Tikhonravov, cibles énergétiques).
- À 45°, le matériau le plus éloigné de la corde F–H est ε3 = √(εF·εH), soit n3 = 1,8008, indépendamment de l'angle.
  Écart à la corde relatif à ce maximum : E 1,65 → 89,4 % ; moyenne arithmétique (1,927) → 93,7 %.
- Contre-effet : un E plus haut renforce les miroirs F du peigne (|y − 1/y| 0,466 → 0,684, ×1,47) et aggrave le
  verrou 1.
- Test (`indice3.py`, E → 1,80 à déphasage conservé, 2 × q16 + minimax 8, interne) : 1,80 → 1,5443 contre témoin
  1,65 → 1,001886. Non concluant : la substitution casse l'interférence (départ w 179,9). Il faudrait une synthèse
  globale propre à n3 = 1,80.

## 8. Ce qui reste

- Recherche globale stricte : adapter `piste.py` (DEEP de `GE64_R2/c21_wss64`, qui exige cœur libre et 64 nm) à
  « toutes couches ≥ 5,001 » et à une bande de 63,80–63,85 nm. Heures à jours, chances faibles : le record
  vient lui-même d'une recherche par paliers de la famille C21.
- Synthèse globale avec E = 1,80 pour trancher le §7.

## 9. Fichiers

- `designs/` : les quatre designs vérifiés du §0 et du §4 (ordre verre → air). Colonne « fichier » de
  `verification.txt` : w sur la bande propre du design ; colonne w : sur 64 nm.
- `scripts.zip` : scripts de `scratch_wssmax/plancher_peigne/` (19 fichiers, zippés pour rester hors de `ruff`).
  `optique.py` pointe en dur vers `studies/oic2019_problem_a/oic2019a_alt/GE64_R2` ; `verifier_ext.py` attend d'être
  à cinq niveaux sous la racine.
- Journal pas à pas : `scratch_wssmax/REPRISE.md` (worktree `peaceful-dijkstra-f1121c`, non suivi par git).
