# CERTUS — état du projet

> État présent et décisions de 👤 (tenu en place ; historique dans `git log` et `reports/`). Règles : [`CLAUDE.md`](../CLAUDE.md). À la demande : [`CHANTIERS_RESTANTS.md`](CHANTIERS_RESTANTS.md), [`ETAT_acquis.md`](ETAT_acquis.md), [`REGLES_reference.md`](REGLES_reference.md).
> Mis à jour le 2026-11-20.

## 0. Reprise — à lire en premier, à tenir à jour

**Liste active** : [chantiers](CHANTIERS_RESTANTS.md) (ouverts seulement). Grille auto (dimensionnée par la TOT max ou le N max de la fenêtre) et sélection robuste DESIGN : optionnelles ([guide DESIGN](../pages/CERTUS_DESIGN.html#design-options)).

**Branche** : `master`, poussée sur ordre de 👤 (`sparse-checkout` écarte les gros artefacts ; `git sparse-checkout disable` les restaure). **Python de référence : 3.15.2** (`requirements.lock`).

**Répertoire unique (consigne absolue 👤 2026-11-19)** : travailler **exclusivement** dans le dépôt Drive `certus1111` (`D:\drivfl\...\CERTUS\certus1111`) — jamais de clone ni de déplacement ailleurs (ex. `C:\dev`).

**Dernière validation complète** : le 2026-12-22 sous Windows sur `361d88f1` (DESIGN oblique : recherche mémétique, descente exacte et minimum local certifié), `validate_parallel.py` : oracle 1 481, unit 6 743 (dont une erreur de charge, verte seule en série), ui 1 815, reste 325, performance 41, ruff, mypy et contrôles documentaires verts, `VALIDATION=GO` ([journal](../../CERTUS-reports/validation_2026-12-22/validation_361d88f1.txt)).

En cas d'écart au bit : rejouer sur [cache Numba vierge](../../CERTUS-reports/refactor_corridors_2026-11-11/cache_numba_arbre_neuf.md). **Décisions réservées à 👤** : §5.

## 1. Où en sont les programmes

| programme | état | suite |
|---|---|---|
| **Calcul (STRAT)** | étalon `r75x2`, fente 2 nm. Recherche locale finale avec garde au corridor. Sans rampes : aucun plan optique pur déposable ; avec secours Rate : tous déposables au modèle Rate (§7) | [chantiers](CHANTIERS_RESTANTS.md) |
| **Conception (DESIGN)** | mémétique, champion sans couche < 5 nm + relances par défaut ; séparatrice 400–1200 nm à 0,000135 ([bilan](../../CERTUS-reports/DESIGN_bs5050_2026-10-22/bilan.md)) | [chantiers](CHANTIERS_RESTANTS.md) |
| **RE** | indices tabulés en `n − ik` ; hors table, prolongement constant + avertissement | — |
| **Base de dépôts** | 140 monocouches Photon RT (`example/database_depots/`) chargées par INDEX (`references_index.json`, `scripts\bench_base_depots.py`) : 9/11 références à < 2 % d'épaisseur, 2 écarts documentés. T et R appariés à la lecture (13 paires) ; option `tlu_full_range` (inactive) ; RE : `scripts\re_depuis_depot.py` pour les références absolues (1/11), normalisées refusées | [chantiers](CHANTIERS_RESTANTS.md) |
| **Exécutable gelé** | OpenMP, 422 Mo, construit à `183ebcd9` (2026-11-20) hors Drive dans `%TEMP%\certus_gel_1120`, `release_checks` vert ([bilan](../../CERTUS-reports/nuit_2026-11-19/gel/bilan.md) ; `BUILD_COMMIT.json`, `licenses/`). OpenMP gardé (TBB PyPI sous licence Intel hors GPL ; oneTBB Apache-2.0 optionnel) | [chantiers](CHANTIERS_RESTANTS.md) |
| **Qualité** | CI Linux (calcul) + Windows (UI/gel), `mypy` bloquant, contrôles doc dans `lint.yml`, `pip-audit`, `gitleaks`, tests isolés, 0 arête montante | [chantiers](CHANTIERS_RESTANTS.md) |
| **Validation externe** | 🔴 **aucune** : STRAT n'est validé que contre lui-même (dépôts réels du dichroïque annulés, 👤 2026-10-06) | — |

## 2. Repères mesurés — conditions précisées par ligne

Six bancs officiels du 2026-12-20 à 180 tr/min, code `5951656a`, graine 42 ([bilan](../../CERTUS-reports/bancs_180rpm_2026-12-20/bilan.md)) — SEEL du `RESULT`, plantage de `RANK00`, meilleur ELITE en score :

| composant | SEEL (nm) | plantage RANK00 | `STRAT_BEST_ELITE` | condition |
|---|---:|---:|---:|---|
| dichroïque 48 c., `JSON-strat-example` | **0.1721 nm** | 0 % | 0.007699 | premium ; fente 2 nm (recherche) ; 2 287 strat., 7 blocs |
| passe-bande 3 cav., vrai 35 c. | **0.4199** | 0 % | 0.055203 | deep ; fente 2 nm (recherche) ; 1 600 strat., 23 blocs ; 0.3466 à 0.125 nm/tour, écart dû à la cadence seule (expérience du bilan) |
| passe-bande 3 cav. deep livré, 36 c. | **0.3625** | 0 % | 0.035091 | deep livré ; fente 2 nm (recherche) ; 1 554 strat., 29 blocs |
| aléatoire `JSON-strat-random75`, 75 c. | **0.2244** | 0 % | 0.017443 | fast livré ; fente fixe 2 nm ; 1 901 strat., 45 blocs |
| aléatoire ×2 `r75x2`, fente native 1 nm | **0.4842** | 0 % | 0.072916 | deep livré ; fente fixe 1 nm ; 4 035 strat., 63 blocs |
| `r75x2` rampes livrées, fente 2 nm | **0.5612** | 0 % | 0.078731 | deep livré ; fente fixe 2 nm ; 3 866 strat., 10 blocs ; recherche locale refusée, le premier est un ELITE |
| passe-bande 5 cav., 99 c., 4 témoins | **0,544** (graine 42) | 0 % | | mesuré le 2026-11-20 à 0.125 nm/tour, non re-mesuré ; fast ; fente 2 nm ; partition 0-22-42-76-99 ; `index_corridor_fixed_domain` armé ([rapport](../../CERTUS-reports/STRAT_A3_99c_grille_2026-10-24/bilan.md)) |

**Lire ces chiffres :**
- 🔴 Le `RESULT` porte le verdict du contrôle d'acceptation de la recherche locale : comparer aussi `STRAT_BEST_ELITE`, qui n'en dépend pas ([bilan](../../CERTUS-reports/nuit_2026-11-19/bilan_6_ecarts_35c_36c.md)).
- 🔴 SEEL non comparables d'un composant à l'autre (§7) ; à 150 tirages σ ≈ 6 % (consensus `r75x2` σ ≈ 1,8 %) : < ~8 % indiscernables.
- Comprennent le **biais de fente** ; garder `RESULT` et `RANK00` séparés (R130) ; structure > longueur pour la difficulté ; `100 %` en `fast` ne conclut rien.
- Banc : `CERTUS_BENCH_TIMEOUT_S = max(5400, 4 × durée)` (`WAIT_TIMEOUT=` -> `RESULT=None`).

## 3. Ce que 👤 a décidé — ne pas rouvrir sans mesure qui le contredise

### Réglages

| réglage | valeur |
|---|---|
| cadence machine | 180 tr/min (3 Hz), 1 lecture témoin/tour, 1 pt / 0.1667 nm (`RATE_TURN_NM` = 0.5/3) à 0.5 nm/s (👤 2026-12-20) |
| bruit de lecture | ±0,05 point (`A = 5e-4` en T) |
| `reading_smoothing_window` | 1 (inactif) en exploitation ; 8 lectures dans le modèle figé |
| `tp_hysteresis_factor` | 1,66 dans `JSON-strat-example` (0,0 hors JSON) ; `tp_hysteresis_floor` 0,000415 (maintenu 2026-10-23, [analyse](../../CERTUS-reports/ANALYSE_claude_2026-10-22/bilan.md)) |
| `phase_a_level_margin_factor` | 1,66 dans `JSON-strat-example` (0,0 hors JSON) |
| `index_corridor` | 0,005 en indice absolu, actif |
| DESIGN global (2026-10-23) | mémétique, 1000 enfants, pop. 30 (`_memetic_children = 0` : PGLOBAL) ; champion sans couche < 5 nm ([bilan](../../CERTUS-reports/DESIGN_bs5050_2026-10-22/bilan.md)) |
| `photometric_curvature_amp` ; `affine_scale_amp`, `affine_offset_amp` | 0,00375 ; 0,0 par défaut (sondes : 0,05 et 0,02) |
| arrêt et étalonnage STRAT | arrêt tardif (`oms_arming` = 1, 👤 2026-11-19), étalonnage parfait (2026-11-17) ([bilan](../../CERTUS-reports/chantier44_etape3_2026-11-17/bilan.md)) |
| `allow_rate`, `rate_by_swing`, `rate_rescue` (`rate_rescue_few` 10) | vrais (2026-10-12) |
| `elite_rate_moves`, `elite_rate_max_candidates` | vrai, 120 (2026-10-13) |
| `strat_local_search` | actif : recherche/contrôle ±0,010, garde au corridor configuré (`strat_local_search_guard`, 2026-10-23) ; toute la grille λ, arrêts libres à 1 %, pénalisés jusqu'à 5 % (👤 2026-12-23) |
| `slit_bias_enabled` | vrai, nominal 2 nm (opérateur : 5 / 1 / 0,5 nm, bruit ÷1,5 / ×2 / ×5) |
| profondeurs par mode (fast / premium / deep) | `robustness_num_runs` 50 / 150 / 300, `n_screen_runs` 10 / 25 / 50, `dp_top_k` 20 / 40 / 100 ; `[MODE]` prime |
| graine réf. ; pas λ contrôle ; `machine_sampling_dd` | 42 ; 1 nm (`scan_wl_step`) ; 0 figé (~21 pts/couche, optimiste faux PT) |
| cible spectrale ; mode par défaut | non pondérée ; `premium` |

**Chaîne de lecture (OMS 5100), figée 2026-08-08** : 1 lecture/tour, bruit additif borné ±0,05 pt (`σ = A/3`) i.i.d., lissage 8 lectures dans le modèle seul, seuil PT `1,00 A` à `k = 8` (1/√k réfutée), délai nul, marge `5 σ` (`1,66 A`). Hors modèle (à laisser) : σ(T, λ), grenaille, bruit multiplicatif/corrélé.

### Règles gravées

- Une λ de contrôle est interdite si, sous bruit, elle risque faux PT ou non-arrêt ; marge comptée **en transmission** sur grille `_resolve_monitoring_wavelength_grid`. Heuristiques (15-85 %, amplitude, swing) = explicatives, jamais couperets.
- **Rate interdit couches 0 et 1** (`RATE_MIN_LAYER = 2`) ; vitesse calculée sur couches du même matériau contrôlées optiquement ; Rate lègue son erreur en boucle ouverte.
- **SEEL = 2 × √score** (nm) ; classement : classe à 0,01 nm du meilleur SEEL, puis rendement, puis marge critique (R130). `fast` crible, `extreme` sans justification ; Monte-Carlo note, ne choisit pas.
- Multi-témoins = faisabilité (« New test glass at layers: », `witness_reset_layers`, vide par défaut). Saphir unique : Sellmeier id 3 partout (2026-10-12).

### Exceptions accordées (CLAUDE.md §11)

| date | règle | portée | raison |
|---|---|---|---|
| 2026-11-19 | C1 (paramètre inactif par défaut) | SPLINE : `spline_mono_analytic_gradient` et `spline_polish_fd_prefix_maxfun` = 3000 allumés | RMSE meilleur sur les deux exemples ([bilan](../../CERTUS-reports/chantier21_2026-11-19/bilan.md)) |
| 2026-11-19 | C1 (paramètre inactif par défaut) | SUBSTRATE : `sellmeier_ir_pole` allumé | écart au niveau du bruit sur substrats du catalogue ([bilan](../../CERTUS-reports/chantier05_2026-11-18/bilan.md)) |
| 2026-11-19 | C1 (paramètre inactif par défaut) | STRAT : `strat_local_search_fresh_id` allumé (l'identifiant exporté du plan affiné change, le parent dans `parent_strategy_id`) | identifiants uniques contrôlés sur toute la liste (8 bancs sur 8 portaient l'identifiant du parent, [analyse](../../CERTUS-reports/ANALYSE_claude_2026-10-22/bilan.md)) |
| 2026-11-20 | décision | SPLINE : budgets de la passe 2 d'Auto-Best au quart (2 500 / 5 000 / 10 000) | TSIO2 garde 84 % du gain pour 25 % du temps, TOTAL inchangé ([bilan](../../CERTUS-reports/nuit_2026-11-19/bilan_4_spline_chrono.md)) |
| 2026-11-19 | décision D98 | STRAT : arrêt tardif (`oms_arming` = 1) au lieu de l'attente sans fin | même meilleur SEEL, 101 plans optiques purs déposables contre 0 ([rapport](../../CERTUS-reports/STRAT_modele_d_arret_D96_D98_2026-10-12.md)) |
| 2026-12-20 | C1 (bits par défaut) | STRAT : `RATE_TURN_NM` et `SAMPLE_DD` passent de 0.125 à 0.5/3 nm (changé dans `22a809f2`) | la machine tourne à 180 tr/min (👤) ; repères du §2 re-mesurés le 2026-12-20 (99c non re-mesuré) |
| 2026-12-20 | interdit 7 (source unique TMM) | `certus/physics/certus_tmm_smatrix.py` (Redheffer, Parratt), appelé seulement par `certus/api.py` avec `method="smatrix"` ; aucun optimiseur ni gradient ne l'utilise | contrôle croisé optionnel d'Abelès (métaux épais, ondes évanescentes) ; Abelès reste le moteur des résultats |
| 2026-12-22 | C1 (bits par défaut) | DESIGN : la descente alterne seule LM et Newton cubique (`adaptive_descent`) ; option `memetic_polisher` retirée, L-BFGS-B seulement sans dérivées exactes | règle de 👤 : garder la meilleure, débrancher les autres ; 5 problèmes sur 5 à temps égal, graines neuves (`reports/design_newton_cubique_2026-12-22/bilan.md`) |
| 2026-12-23 | C1 (égalité au bit) | STRAT, deux tests seulement : `test_neutral_parameters_match_the_legacy_call` et `test_a_zero_oms_calibration_error_amp_changes_nothing` tolèrent 1e-6 nm | deux compilations Numba du même noyau diffèrent de 5.4e-9 nm, sans portée physique (👤) ; `c1_diff.py` reste au bit |
| 2026-12-23 | C1 (paramètre inactif par défaut) | STRAT : `strat_local_search_span_nm` = 0 (toute la grille) et `strat_local_search_accept_stops` allumés ; 60 et `false` rendent la recherche d'avant | le résultat dépendait du nombre de couches Rate du départ ; « j'accepte un faible taux d'échecs » (👤) ([mesures](../../CERTUS-reports/validation_strat_2026-12-23/bilan.md)) |

### STRAT

- [LAM / INT, MD498 sur silice, 17 décembre 2026](../../CERTUS-reports/LAM_MD498_H800_2026-12-17/README.md) — indices HELIOS H800 vérifiés, transfert en QWOT à 0°, choix de R3, simulations de tolérance et étude à un témoin avec Rate.

- `RESULT` = score du 1er : P95 RMSE pire des 3 bruits (tirages plantés compris) ; consensus = moyenne + `consensus_std_weight × σ` (1 graine ∞ rejette la stratégie, 👤 2026-11-15). Historique POEM : 4 couches, 16 points.
- **Arrêt** : ancre + inversion exactes POEM ; **OMS s'arrête tard** au dernier extremum (`oms_arming` = 1, 👤 2026-11-19, lecture brute ; [rapport](../../CERTUS-reports/STRAT_modele_d_arret_D96_D98_2026-10-12.md)).
- **Rate** : posé au temps (`_rate_layer_thickness`), secours Rate, ELITE conserve/déplace Rate, optique possible après Rate ; `rate_rescue_hard` inactif. `rank_refined_first` gardé (2026-11-17, [mesure](../../CERTUS-reports/suite_2026-11-17/classement_recherche_locale.md)).
- Threads Numba robustesse : 4 si ≥ 16 cœurs logiques, sinon 2 (`task_numba_threads`), bit-identique.

### DESIGN, INDEX, RE et logiciel

- DESIGN : bornes propres aux couches opaques ; pas de pol « Avg » ; 4 comportements par défaut acceptés (R29).
- INDEX : absorption substrat affichée silicium seul ; stop IR garde le raffiné ; Phase 2 lit toute l'étendue des données ([chantiers](CHANTIERS_RESTANTS.md)).
- RE : 2 rayons divergence ; pénalité QWOT gardée ; avertir sans refuser extrapolation. Matériau absent refuse calcul ; Nb2O5 « Syrus » brut > 4 µm.
- `uv sync --upgrade` ; **fastmath gardé** ; tolérance C1 `10⁻¹⁰` pour code mort ; hub sans warmup JIT.
- GPL-3.0 ; gel via environnement jetable `requirements.lock` + licences. `certus_re` sous CC BY 4.0.
- Threads Numba : OpenMP, sauf STRAT et RE sous TBB optionnel (`certus_core.TBB_THREADING_LAYER`, 👤 2026-11-15 : juge de paix 1 074 s vs 1 339 s mêmes bits ; RE 17,5 s vs 28,2 s ; [STRAT](../../CERTUS-reports/audit_oms5100_2026-11-15/profil_strat_complet/bilan.md), [INDEX/RE](../../CERTUS-reports/audit_oms5100_2026-11-15/tbb_index_re/bilan.md)).
- Fusion `master` soumise à 👤. Caps entrypoints dans `tests/unit/test_the_ai_entry_points_stay_small.py` (à abaisser librement).
- Benchmarks litt. (2026-10-30) : Trubetskov 2020 (octave) / miroir chaud / antireflets hors champ ; OIC 2016 doit battre `0,0139`.
- Décisions 2026-11-20 (👤) : RE garde le refus des références normalisées (T/T_sub) ; budgets de la passe 2 SPLINE au quart.
- Décisions 2026-11-19 (👤) : politique stricte `ValueError` (D108/D109/D114 : `NaN`/`Inf`, `d < 0`, `k < 0`, `n_sub <= 0`) ; retrait du plancher `ε1 ≥ 1` dans INDEX ; `strat_local_search_fresh_id` par défaut ; optionnels P3 écartés (dérive Rate, guides HTML offline, bande fichiers récents étendue) ; consigne absolue de rester exclusivement dans le dépôt Drive `certus1111` (jamais cloner/déplacer ailleurs).

## 4. Limites et travaux ouverts

Chantiers ouverts : [`CHANTIERS_RESTANTS.md`](CHANTIERS_RESTANTS.md). Limites : guides [DESIGN](../pages/CERTUS_DESIGN.html#design-limits) et [STRAT](../pages/CERTUS_STRAT.html). Cache Numba : [mode opératoire](../../CERTUS-reports/refactor_corridors_2026-11-11/cache_numba_arbre_neuf.md).

## 5. Ce qui attend une décision ou action de 👤

| sujet | enjeu |
|---|---|
| **avis de tiers** | DLL Visual C++ (`THIRD_PARTY_NOTICES.md`) : droit de redistribution Microsoft avant release binaire publique |
| **paquet `certus_re`** | mise à jour Zenodo avec citation saphir (Malitson & Dodge 1972) |
| **publication** | vitrine, autorisation écrite Tikhonravov 1996 (`example/example_design/JSON-design-reference-tikhonravov-1996-published-design.json`) |
| **hors-IA** | 5 PR Dependabot CI #10–#14 (41) sur GitHub ; essais humains U13 (33) bloqués sur date/testeurs |
| **bancs et cache Numba** | repères STRAT reproductibles au bit seulement à état de cache égal : bancs sur cache vierge, ou cache propre à la validation ([chantier 8](../../CERTUS-reports/chantier08_2026-11-20/bilan.md)). Même chose pour le profil RMSE(d) de SPLINE, amplifié : un gradient décalé de 4e-17 envoie L-BFGS-B dans un autre minimum local, 9 points à chaud contre 31 à froid sur un cas réel ; décider s'il faut un profil robuste (multi-départ) ([mesure](../../CERTUS-reports/plan_amelioration_2026-12-20/sensibilite_spline_cache.md)) |
| **corridors d'épaisseur SPLINE** | afficher l'intervalle accepté par le seuil plutôt que trois pas garantis de chaque côté ; mémoire 50 de L-BFGS-B en mode par défaut (change les résultats) ; autres décisions du chantier : [bilan de clôture](../../CERTUS-reports/cloture_top3_2026-12-22/bilan.md) |
| **contrôle de la recherche locale** | défaut de `strat_local_search_check_seeds` : garder 2 (proposé) ou passer à 6, qui coûte la recherche locale au 36c ([bilan](../../CERTUS-reports/chantier07_2026-11-20/bilan.md)) |

## 6. Ordre de travail

[`CHANTIERS_RESTANTS.md`](CHANTIERS_RESTANTS.md) (priorité, complexité, dépendances, P1).

## 7. Les composants d'essai

| composant | fichier (`example/example_strat/`, sauf mention) | couches | plage | rôle |
|---|---|---|---|---|
| dichroïque | `JSON-strat-example.json` | 48 | 400–700 nm | juge de paix (front ~545 nm) |
| 3 cavités | `JSON-strat-bandpass-3cav.json` | 35 | 600–660 nm | résonance bande étroite |
| aléatoire | `JSON-strat-random75.json` | 75 | 550–750 nm | teste généralité hors structure |
| 5 cavités | `JSON-strat-bandpass-5cav-99c.json` | 99 | 610–655 nm | cas dur |
| aléatoire ×0,5 | `reports/serie_echelle_r75/cfg_x0.5.json` | 75 | 550–750 nm | série d'échelle mince |
| aléatoire ×2 | `JSON-strat-random75-x2-fabricable.json` (1 nm) ; `JSON-strat-random75-x2-fabricable-2nm.json` (2 nm, rampes) | 75 | 550–750 nm | étalon épaisseur doublée |

Une règle n'est acquise que si elle survit sur empilement **sans structure**. Série d'échelle (`reports/serie_echelle_r75/`) : H800-Nb2O5/SiO2, λ₀ 633 nm, ×0,5..×2 (QWOT 57,4–229,8). ×0,5 à 1 témoin : secours Rate requis ; ELITE Rate : **0,4347 / 0,3967 / 0,3967 nm** (2026-10-12). Modèle Rate STRAT = vitesse estimée à l'entrée de la queue, erreur commune sans dérive.
