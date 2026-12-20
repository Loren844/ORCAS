# Modèle physique

Bibliothèque Python qui décrit l'évolution de l'eau d'un bassin sous l'effet de ses actionneurs.
Elle est utilisée par le [simulateur](../simulator/README.md) pour jouer le monde physique, et le
sera par le jumeau numérique pour prévoir et recaler.

Pure : pas d'entrée / sortie, pas d'horloge, pas d'aléa caché. Chaque fonction prend un état et
un pas de temps et renvoie un nouvel état.

## Principe

Chaque grandeur suit une équation différentielle du premier ordre, intégrée **exactement** sur un
pas à actionneurs constants :

    dx/dt = source − k · x   ⇒   x(t + dt) = x_eq + (x(t) − x_eq) · exp(−k · dt),  x_eq = source / k

Le pas n'a donc pas de limite de stabilité : le simulateur peut accélérer l'horloge (×600, pas
simulé de 10 min) sans faire diverger le modèle. Les paramètres d'un bassin (`TankParams`) sont
tirés à ±10 % autour des valeurs ci-dessous (`sample_params`), à partir d'une graine, pour que
deux bassins d'un même profil ne soient pas identiques. Puissances et débit sont dimensionnés sur
le volume (2 000 L par défaut).

| Actionneur | Effet dans le modèle |
|---|---|
| A01 chauffage | +2 000 W thermiques dans l'eau |
| A02 groupe froid | −1 600 W thermiques (consomme 640 W) |
| A03 aérateur | Échange d'O₂ fortement accéléré |
| A04 pompe | Circulation : échange d'O₂ et filtre biologique (ammoniaque) ; débit S13 |
| A05 injecteur | Une impulsion = une dose de correcteur pH, si le réactif le permet |
| A06 éclairage | Photosynthèse : produit de l'O₂ et fait remonter le pH |

## Température (`thermal.py`)

    dT/dt = (T_local − T) / τ + P / C

L'eau relaxe vers la température du local `room_c` (non mesurée) avec la constante de temps
`tau_h` = 12 h ; les actionneurs apportent une puissance nette `P` (chauffage positif, froid
négatif) dans la capacité thermique `C = 4 186 J/(L·K) × volume`. À 2 000 L, le chauffage seul
monte l'eau d'environ 0,9 °C/h, et son équilibre est `T_local + P · τ / C` (≈ +10 °C au-dessus du
local).

Incidents : panne de clim (INC-08) = `room_c` relevé, tous les bassins dérivent ensemble ;
chauffage HS (INC-01) = A01 sans effet, l'eau tend vers le local.

## O₂ dissous (`oxygen.py`)

    dO/dt = k · (O_sat(T, S) − O) + P_photo · éclairage − R

- `O_sat` : solubilité à saturation, polynôme usuel en température (14,6 mg/L à 0 °C, 8,1 à
  26 °C), corrigée de −0,55 % par ‰ de salinité ;
- `k` : échange avec l'air, somme de la surface (0,1 /h), de la circulation (0,3 /h, pompe en
  marche et amorcée) et de l'aérateur (6 /h, constante de temps d'une dizaine de minutes) ;
- `R` = 0,6 mg/L/h : respiration des animaux et des bactéries ; `P_photo` = 0,4 mg/L/h sous
  l'éclairage.

Aérateur arrêté, l'O₂ baisse en quelques heures vers un équilibre bas ; pompe désamorcée (INC-06),
la circulation ne contribue plus et l'O₂ baisse aussi.

## pH

    dpH/dt = dérive + photosynthèse · éclairage,  plus les doses en cours de mélange

- dérive lente vers l'acide (−0,008 /h : respiration, nitrification), compensée en partie par
  l'éclairage (+0,012 /h) ;
- chaque impulsion d'A05 ajoute une dose (+0,025 à 2 000 L) qui se mélange avec une constante de
  15 min (`ph_unmixed`) : une commande n'a pas d'effet instantané ;
- borné à [0, 14].

## Salinité

    S(t + dt) = S(t) · exp(évaporation · dt)

L'évaporation concentre le sel (+0,2 % par jour) faute d'appoint d'eau douce. Seuls les profils
marins (A et C) ont une sonde (S06).

## Ammoniaque

    dNH₃/dt = production + libération du repas − k_bio · NH₃ · circulation

- `production` : excrétion continue des animaux, selon le profil (0,002 à 0,004 mg/L/h) ;
- `k_bio` = 0,4 /h : élimination par le filtre biologique, seulement si l'eau circule (pompe en
  marche et amorcée) ; à l'équilibre, NH₃ = production / k_bio (0,005 mg/L en profil A) ;
- **nourrissage** (`feed`) : la nourriture d'un repas (`food_mg_l`, 0,06 mg/L d'équivalent
  ammoniaque par défaut) se décompose avec un taux de 0,5 /h. Avec le filtre biologique, le pic
  d'ammoniaque arrive 2 à 3 h après le repas, à environ 0,03 mg/L en profil A : au-dessus du seuil
  d'alerte (0,02), sous le critique (0,05). Le capteur S08 ne mesurant que toutes les 6 h, seule
  une mesure déclenchée par le contrôleur voit ce pic.

Pompe arrêtée ou désamorcée, plus rien n'élimine l'ammoniaque : elle s'accumule.

## Réactif pH

Le niveau du réservoir (S19) baisse de 0,5 % par dose injectée ; sous une dose disponible,
l'injection n'a plus d'effet. INC-09 fixe le niveau à 15 %.

## Débit et consommation

- débit (S13) : débit nominal de la pompe (50 L/min à 2 000 L, 1,5 renouvellement par heure) si
  elle tourne et est amorcée, 0 sinon ;
- consommation (S18) : somme des puissances électriques des actionneurs en marche (pompe 80 W,
  aérateur 40 W, éclairage 150 W, chauffage 2 000 W, froid 640 W, injecteur 15 W pendant une
  dose). Un organe en panne (INC-01) ne consomme rien, ce qui permet à l'edge de vérifier qu'une
  commande a été exécutée (#19).

## Développement

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```
