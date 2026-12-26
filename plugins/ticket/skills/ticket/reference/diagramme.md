# Diagramme : montrer ce qui change

Le lecteur doit voir en cinq secondes ce qui est ajouté, modifié ou supprimé, sans comparer avec le code. Un diagramme qui montre seulement l'état final ne le dit pas.

## Le code

| Marque | Sens | Ce qu'on écrit |
|---|---|---|
| 🟢 | ajouté | `🟢 ajouté` |
| 🟠 | modifié | `🟠 avant → après` : `🟠 varchar(20) → enum`, `🟠 nullable → obligatoire`, `🟠 ancien nom : statut` |
| 🔴 | supprimé | `🔴 supprimé`, et la ligne reste dans le diagramme |
| rien | inchangé | aucune marque |

- **La couleur ne va jamais seule** : toujours un mot à côté de la pastille, pour un lecteur daltonien ou une impression en gris.
- **Ce qui est supprimé reste dessiné** : c'est ce que le lecteur ne peut pas deviner. Un renommage est une modification, pas une suppression plus un ajout.
- **La marque se met au plus précis** : sur la colonne ou la relation. Sur la table seulement si elle est entièrement nouvelle ou supprimée, et alors pas sur chacune de ses colonnes.
- **Une table voisine inchangée** se réduit à sa clé et aux colonnes qui portent la relation.
- **La légende se met une fois**, juste au-dessus : `🟢 ajouté · 🟠 modifié (avant → après) · 🔴 supprimé · sans marque : inchangé`.
- **Les marques se tirent du diff contre la branche cible** de la MR (migration comprise), jamais de mémoire. Une MR empilée se compare à sa propre base.
- **Relire le rendu** dans la MR après l'avoir postée : une erreur de syntaxe affiche un bloc rouge à la place du dessin.

## Tables

```mermaid
erDiagram
    LIVRE ||--o{ EMPRUNT : "a"
    EMPRUNT ||--o{ AMENDE : "🟢 ajouté : entraîne"
    LIVRE {
        int id PK
    }
    EMPRUNT {
        int id PK
        int livre_id FK
        datetime rendu_le "🟢 ajouté"
        string statut "🟠 varchar(20) → enum"
        bool prolonge "🔴 supprimé"
    }
    AMENDE {
        int id PK "🟢 table ajoutée"
        int emprunt_id FK
    }
```

Pas de `classDef`, de `style` ni d'alias `TABLE["…"]` dans un `erDiagram` : une version de Mermaid qui ne les connaît pas n'affiche plus rien. Une table nouvelle ou supprimée porte donc sa marque sur sa clé.

Dès trois changements, ajouter dessous un tableau « Changement / Avant / Après / Pourquoi », une ligne par marque. Il dit ce que le dessin ne peut pas dire : valeur par défaut, reprise des lignes existantes, retour arrière possible ou non.

## Structures de code

Même code dans un `classDiagram`, avec la marque en fin de membre : `+envoyer(Recu) bool 🟢 ajouté`. Réservé aux types dont la forme change, pas à toutes les classes touchées.

## Flux et états

Même code dans le texte de la flèche : `Site->>Mail: 🟢 ajouté : envoyer le reçu`, `EnCours --> EnRetard : 🟠 21 j → 14 j`. Une étape supprimée garde sa flèche, marquée 🔴.
