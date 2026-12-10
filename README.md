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
les tables et index de mesures/alertes s'ils n'existent pas et ajoute la colonne
JSONB des interfaces aux bases déjà créées. Le compte configuré doit donc pouvoir
créer ces objets et modifier la table des mesures. Les identifiants viennent des
variables `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` et `PGPASSWORD` (exemple dans
`.env.example`) ou de `NETACTIVITE_DATABASE_URL`. Le programme charge
`.env` automatiquement depuis la racine du projet au démarrage. Les variables
déjà exportées dans le processus gardent la priorité. Copie le modèle puis ajoute
tes paramètres locaux :

```bash
cp .env.example .env
# Modifie ensuite .env avec les paramètres de ta base et de l'équipement SNMP.
```

Dans IntelliJ IDEA, tu peux aussi définir des variables dans la configuration
Python; ces valeurs remplacent celles de `.env`. Les mots de passe restent dans
l'environnement du processus et ne sont pas écrits dans les journaux.

## Lancement

Dans un terminal ouvert à la racine du projet :

```bash
.venv/bin/python -m netactivite
```

Par défaut, NetActivite vérifie les cibles TCP, HTTP et les équipements SNMP toutes les 30 secondes.
Il alerte immédiatement si la disponibilité ou le code HTTP diffère de la
configuration, vérifie le texte HTTP attendu et déclenche une alerte de latence
après trois dépassements consécutifs. Pour une cible `device`, il lit `ifName` et
`ifOperStatus` dans IF-MIB, affiche tous les états relevés et compare les interfaces
déclarées dans `expected_interfaces`. Une interface absente ou dans un état différent
déclenche une alerte propre à cette interface. Les mesures conservent les états
dans `interface_statuses` en JSONB. Arrête la surveillance avec `Ctrl+C`.

La sonde d'équipement utilise SNMP v2c sur UDP 161 par défaut. Définis
`NETACTIVITE_SNMP_COMMUNITY` dans l'environnement de lancement (voir `.env.example`);
la communauté n'est jamais enregistrée dans le YAML, les mesures ou les journaux.
Utilise une communauté en lecture seule et limite son accès aux machines de supervision,
car SNMP v2c ne chiffre pas la communauté sur le réseau. Configure les noms exacts
retournés par `ifName` dans `expected_interfaces`; les états admis sont `up`, `down`,
`testing`, `unknown`, `dormant`, `not-present` et `lower-layer-down`. Tant que la
communauté n'est pas définie, l'équipement apparaît comme **NON SONDÉE**.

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

La configuration par défaut charge `config/targets.yaml`. La CLI affiche l'état,
la latence et, pour HTTP, le code reçu; pour un équipement, elle affiche l'état de
chaque interface. Les seuils et réponses attendues se règlent par cible dans le YAML.
Chaque cycle est enregistré de façon transactionnelle dans `netactivite_measurements`
et `netactivite_alerts`; le journal JSONL des alertes reste également disponible.
