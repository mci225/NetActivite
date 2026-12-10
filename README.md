# NetActivite
Surveillance réseau en Python : sondes TCP/HTTP, alertes et historique PostgreSQL.

## Installation

À la racine du projet, crée l'environnement virtuel s'il n'existe pas, puis
installe NetActivite en mode éditable :

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

## PostgreSQL

NetActivite se connecte à une base PostgreSQL existante. Au démarrage, il crée
les tables et index de mesures/alertes s'ils n'existent pas. Le compte configuré
doit donc pouvoir créer ces objets dans la base. Les identifiants viennent des
variables `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` et `PGPASSWORD` (exemple dans
`.env.example`) ou de `NETACTIVITE_DATABASE_URL`. Le programme ne charge pas
automatiquement `.env` : dans un terminal zsh, tu peux charger un fichier local ainsi :

```bash
cp .env.example .env
# Modifie ensuite .env avec les paramètres de ta base.
set -a
source .env
set +a
```

Dans IntelliJ IDEA, configure ces variables dans les variables d'environnement
de la configuration Python. Les mots de passe restent dans l'environnement et
ne sont pas écrits dans les journaux.

## Lancement

Dans un terminal ouvert à la racine du projet :

```bash
.venv/bin/python -m netactivite
```

Par défaut, NetActivite vérifie les cibles TCP et HTTP toutes les 30 secondes.
Il alerte immédiatement si la disponibilité ou le code HTTP diffère de la
configuration, vérifie le texte HTTP attendu et déclenche une alerte de latence
après trois dépassements consécutifs. Une cible `device` reste différée à l'étape 4.
Arrête la surveillance avec `Ctrl+C`.

Les alertes et leurs rétablissements sont affichés et ajoutés à
`logs/alerts.jsonl`. Pour choisir un autre fichier de journal :

```bash
.venv/bin/python -m netactivite --alerts-file /chemin/vers/alerts.jsonl
```

Pour effectuer un seul cycle :

```bash
.venv/bin/python -m netactivite --once
```

Pour choisir l'intervalle entre les cycles (en secondes) :

```bash
.venv/bin/python -m netactivite --interval 10
```

Pour utiliser un autre inventaire :

```bash
.venv/bin/python -m netactivite --config chemin/vers/targets.yaml
```

Dans IntelliJ IDEA, crée une configuration **Python** avec les paramètres suivants :

- **Module name** : `netactivite`
- **Working directory** : la racine du projet (`$PROJECT_DIR$`)
- **Python interpreter** : `.venv/bin/python`
- **Parameters** (facultatif) : `--config chemin/vers/targets.yaml`

La configuration par défaut charge `config/targets.yaml`. La CLI affiche l'état, la latence et, pour HTTP, le code reçu. Les seuils et réponses attendues se règlent par cible dans le YAML. Chaque cycle est enregistré de façon transactionnelle dans `netactivite_measurements` et `netactivite_alerts`; le journal JSONL des alertes reste également disponible.
