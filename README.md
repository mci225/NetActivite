# NetActivite
Surveillance réseau et télémétrie en temps réel : sondes, détection d'anomalies et stockage PostgreSQL en Python.

## Lancement

Dans un terminal ouvert à la racine du projet :

```bash
.venv/bin/python -m netactivite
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

La configuration par défaut charge `config/targets.yaml`. À ce stade, le point d'entrée valide et affiche les cibles ; les sondes réseau et la collecte PostgreSQL ne sont pas encore implémentées.
