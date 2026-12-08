# Règles communes du nettoyage
- But : supprimer définitivement la rétrocompatibilité et les anciens noms propres (HANE, Amika, MekaHime, アミカ, Yumeko). Aucun alias, aucun repli, aucune migration à la place.
- Ne modifie que les fichiers de ton périmètre. Si un changement en exige un hors périmètre, ne le fais pas : signale-le dans ton rapport.
- La liste fournie n'est pas exhaustive : cherche aussi dans ton périmètre.
- Ne confonds pas avec la compatibilité utile : plateformes (platform_compat.py), serveurs "OpenAI-compatible", alias d'émotions et de sons produits par le LLM. On les garde.
- En cas de doute (perte possible de données ou de fichiers de l'utilisateur), ne supprime pas : signale-le.
- Supprime ou adapte les tests liés au code retiré. N'affaiblis aucun autre test.
- Ne touche pas à docs/LICENSES.md.
- Lance les tests avant et après. test_refactor_guard échoue déjà (script absent).
- Termine par un commit et un rapport court : supprimé, conservé et pourquoi, à faire hors périmètre.
