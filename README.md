# NetActivite
Surveillance réseau en Python : sondes TCP/HTTP, alertes et journal JSONL; le stockage PostgreSQL est prévu à l'étape 3.

## Installation

À la racine du projet, crée l'environnement virtuel s'il n'existe pas, puis
installe NetActivite en mode éditable :

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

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

La configuration par défaut charge `config/targets.yaml`. La CLI affiche l'état, la latence et, pour HTTP, le code reçu. Les seuils et réponses attendues se règlent par cible dans le YAML. Les mesures sont encore conservées en mémoire pendant le lancement; leur stockage PostgreSQL vient à l'étape 3.
