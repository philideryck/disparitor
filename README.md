# Disparitor

Efface un objet, une personne, un logo ou une date incrustée dans une photo, une vidéo entière ou un passage de vidéo.
Tout est calculé sur l'appareil : aucun fichier n'est envoyé en ligne.

## Application de bureau (version conseillée)

`bureau/` contient l'application pour Mac et Windows, sans navigateur : fenêtre en Python et Qt, calculs en C++ (ONNX Runtime, OpenCV, FFmpeg).
Les calculs tournent dans un programme séparé : s'il tombe, la fenêtre et la sélection restent en place et il redémarre seul.

- `Disparitor-Mac.zip` : macOS 14 ou plus récent, puces Apple et Intel.
- `Disparitor-Windows.exe` : installeur pour Windows 10 et 11 (64 bits), sans droits d'administrateur.

```sh
pip install pyside6-essentials onnxruntime opencv-python-headless av numpy pillow pillow-heif pytest
cd bureau && python -m disparitor          # lancer depuis les sources (demande modeles/, voir plus bas)
python -m pytest bureau/tests              # essais
python bureau/paquet/empaqueter.py mac     # ou windows ; l'atelier attendu est décrit en tête du fichier
```

| Fichier de `bureau/disparitor/` | Rôle |
| --- | --- |
| `fenetre.py`, `vues.py`, `style.py` | écran, gestes, frise, lecture en fond |
| `service.py` | programme de calcul séparé, arrêt et reprise |
| `image.py`, `video.py`, `modeles.py` | sélection, suivi, reconstruction, lecture |
| `ecriture.py` | écriture : recopie sans perte, blocs repris après un arrêt, son, sous-titres, contrôle du fichier fini |
| `projet.py`, `lots.py` | projets `.disparitor`, sauvegarde automatique, file d'attente |
| `reglages.py` | préférences, formats, diagnostic |
| `lecture.py` | reconnaissance des lignes de texte et de ce qui y est écrit |
| `guide.py`, `exemples.py` | guide pas à pas, aide illustrée, leçons, dépannage, vidéo d'exemple |
| `incruste.py`, `rebouchage.py` | textes et étiquettes incrustés : recherche, reconnaissance, rebouchage |
| `reconstruction.py` | module de reconstruction : le décor d'un plan repris derrière un texte, au fil de la caméra |
| `veille.py` | empêche la mise en veille pendant un calcul |
| `logo.py` | logos de chaîne et titres incrustés : repérage, retrait par transparence |
| `photo.py` | photos : orientation, transparence, profil de couleurs |

## Version pour navigateur

`Disparitor.html` est un seul fichier autonome (environ 90 Mo, modèles d'IA compris). Un double-clic suffit, même hors ligne.
Navigateur conseillé : Chrome, Edge, Safari ou DuckDuckGo récent. Dans Chrome et Edge, la carte graphique (WebGPU) sert si elle est disponible. Sinon, et toujours dans Safari et DuckDuckGo, le calcul se répartit sur deux cœurs du processeur, avec des modèles réduits : comptez une dizaine de secondes pour une photo.

1. Ouvrir une photo ou une vidéo (bouton, glisser-déposer ou coller).
2. Cliquer sur l'objet, ou l'encadrer. Le pinceau, la gomme, le cadre et le lasso servent à corriger. Penser à l'ombre.
3. Pour une vidéo : régler le passage avec « Début ici » et « Fin ici » ou avec les poignées rouges (la molette zoome dans la barre de temps), dire si l'objet bouge ou reste fixe à l'écran, puis « Vérifier le suivi ». Si la zone décroche sur une image, la corriger et relancer.
4. « Effacer », comparer avant et après, télécharger.

Logo de chaîne (application de bureau) : il est repéré à l'ouverture de la vidéo. Le bouton « Le sélectionner », ou un clic sur le logo, le prend en entier sur toute la vidéo. Un logo à demi transparent est retiré en rendant à l'image sa lumière et son contraste, sans rien inventer ; ses parties opaques sont rebouchées d'après les pixels voisins. Les moments où il disparaît ou s'estompe (publicité, générique) sont reconnus.

Titre, générique, nom d'un invité, étiquette (application de bureau, version 3.0) : aller sur une image où le texte est affiché et l'entourer avec l'outil Cadre, ou cliquer dessus. L'application reconnaît seule qu'il s'agit d'une incrustation (elle reste exactement en place pendant que l'image vit derrière elle), trouve l'instant où elle apparaît et celui où elle disparaît, relève son tracé exact et règle le passage sur sa durée : aucune case à cocher. L'incrustation est rebouchée par l'IA à chaque image, d'après ce qui l'entoure : trait par trait pour un texte, avec un large pan de décor autour pour une étiquette pleine. Plusieurs incrustations se désignent l'une après l'autre : chacune devient un objet, le passage s'étend. Le code est dans `bureau/disparitor/incruste.py` (reconnaissance) et `rebouchage.py` (rebouchage).

Nouveautés de la version 4.0 (application de bureau) :

- « Chercher les textes » trouve les titres, les noms et les étiquettes d'un passage (cinq minutes à la fois). Chaque texte trouvé s'affiche avec sa vignette et ses horaires : on garde ceux qu'il faut effacer. Un texte trouvé en partie se complète au pinceau ou d'un second cadre.
- « Essayer sur une seconde » montre le résultat avant le calcul complet et en estime la durée.
- « Le résultat ne me plaît pas » : on dit ce qu'on voit, l'application revient à la sélection avec le bon réglage.
- Guide pas à pas au-dessus de l'image, aide illustrée (`F1`), deux leçons pratiques sur des exemples fournis, fichiers récents.
- L'ordinateur ne se met pas en veille pendant un calcul, et l'application prévient à la fin.

Nouveautés de la version 5.0 (application de bureau) :

- Seul le passage retouché est recalculé. Pour une vidéo H.264, le reste est recopié octet pour octet, entre deux images clés. Un essai de raccord précède chaque recopie (sur Mac, avec le lecteur d'Apple) ; s'il n'est pas concluant, tout est réécrit.
- Le calcul avance par blocs gardés sur le disque : après un arrêt ou une panne, il reprend au dernier bloc fini. Le fichier fini est relu et comparé à l'original avant d'être proposé.
- Toutes les pistes son, les sous-titres, les chapitres et les informations du fichier sont conservés.
- Les textes sont lus par l'IA : ils portent leur nom dans la liste, le décor n'est plus pris pour un titre, les étiquettes et leur halo partent en entier, les titres animés sont suivis.
- Projets, sauvegarde automatique, file d'attente, même logo retiré de plusieurs vidéos.
- Formats MP4 H.264, MP4 H.265 et MOV ProRes 422, menus, préférences, diagnostic sans nom de fichier.

Version 5.1 : la gomme retire ce qu'elle parcourt de la sélection, quel que soit l'objet (avant, elle n'agissait que sur l'objet en cours, donc sur rien quand plusieurs textes étaient trouvés).

Version 6.0 : module de reconstruction (`bureau/disparitor/reconstruction.py`). Derrière un texte ou une étiquette, le décor n'est plus inventé à chaque image :
- quand le plan continue juste avant ou juste après le texte, son vrai décor est pris sur ces images-là, puis replacé sous le texte à chaque image en suivant le mouvement de la caméra, lumière réglée sur le pourtour ;
- quand le texte dure tout le plan, le décor est inventé une seule fois par l'IA, en 512 px, puis il suit la caméra : il ne fourmille plus ;
- des garde-fous rendent la main au rebouchage image par image : mouvement impossible à suivre, objets qui passent sans cesse derrière le texte, titre animé, image de référence prise dans un éclair ou une animation ;
- sur une photo, l'IA travaille en 512 px au lieu de 256 (mêmes poids, `lama.pack` contient les deux tailles) : sur 18 trous d'essai au décor connu, 0,7 dB de mieux en moyenne, pour un calcul deux fois plus long.

Version 6.1 : le décor remis derrière un texte garde sa vraie teinte. La lumière est réglée par une courbe de tons, d'après l'écart le plus fréquent entre les deux images ; l'ombre portée de l'étiquette ou un objet qui passe ne grise plus un mur clair. Le module rend aussi la main plus tôt quand le décor est inventé et que beaucoup de choses bougent autour.

Raccourcis : `S` clic, `B` pinceau, `E` gomme, `R` cadre, `L` lasso, `H` déplacer, `[` `]` taille, `I` `O` début et fin du passage, `Maj+I` `Maj+O` aller au début ou à la fin du passage, flèches image par image, espace lecture, `Entrée` effacer, `Ctrl+Z` annuler, `Ctrl+S` enregistrer, `Ctrl+Maj+S` enregistrer le projet sous un autre nom.

## Fabriquer le fichier

```sh
npm install
pip install onnx onnxruntime numpy
npm run modeles      # télécharge et compresse les modèles (une seule fois)
npm run construire   # dist/Disparitor.html
npm test
```

`node outils/construire.mjs --leger` produit `dist/web/`, avec les modèles à part, pour un hébergement.

## Organisation

| Fichier | Rôle |
| --- | --- |
| `src/interface.js` | écran, gestes, sélection, montage |
| `src/travail.js` | Web Worker : modèles, lecture et écriture vidéo, suivi, reconstruction |
| `src/moteur.js` | calculs purs, testés : masques, mouvement, fond, raccords |
| `src/exemple.js` | scène dessinée de l'accueil |

Pour une vidéo, le décor caché est repris sur les autres images où il est visible, après recalage du mouvement de caméra. Seul ce qu'aucune image ne montre est inventé par l'IA, une fois, puis réutilisé pour éviter le scintillement.

## Limites

- Un passage n'a pas de longueur maximale : au-delà de 1 500 images, il est analysé par morceaux de 1 500 images, coupés de préférence sur un changement de plan. Le temps de calcul grandit avec la longueur.
- Un objet qui passe derrière un autre ou dans une foule demande souvent une correction du suivi.
- Un décor très proche de la caméra ou qui change sans arrêt se raccorde moins bien.

## Composants tiers

LaMa (Apache-2.0, export ONNX de Carve), MI-GAN (MIT), SlimSAM (Apache-2.0), PP-OCRv5 (Apache-2.0), ONNX Runtime Web (MIT), Mediabunny (MPL-2.0), DM Sans et Syne (OFL).
