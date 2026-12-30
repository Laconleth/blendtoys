# BlendToys

Modelling tools for Blender. Two tools so far:

- **Merge Tool:** merges vertices in one click without breaking the shading
- **Selection Tool:** selects parts similar to the one you picked, and faces hidden inside other parts

![Panel](images/panel.png)

## Installation

1. Download `blendtoys.zip` from [the latest release](https://github.com/Laconleth/blendtoys/releases/latest), do not unzip it
2. In Blender, open **Edit > Preferences > Add-ons**
3. Click the arrow in the top right, choose **Install from Disk** and pick the zip
4. Tick **BlendToys by @laconleth** if it is not ticked already

If you have a 1.x version installed, remove it from the same place first.

Made for Blender 4.1 and newer, tested on 5.0 and 5.3.1.

## Merge Tool

![Original, regular merge and BlendToys](images/before-after.png)

- Merges overlapping vertices and lowers the distance by itself when details would collapse
- Fixes normals and clears old normal data left over from imported models
- Removes duplicate faces
- Reads sharp edges from the original shading, so bevels and pipes stay clean

**How to use**

1. Select the object. Do not merge it beforehand, the add-on does that
2. Press `N` and open the **BlendToys** tab
3. Click **Merge & Fix**
4. Adjust the settings in the box at the bottom left if needed

| Setting | What it does |
|---|---|
| Distance | Vertices closer than this are merged |
| Protect Details | Lowers the distance when it is too large for the model |
| Sharp Edges from Original | Reads sharp edges from the original shading instead of guessing them by angle |
| Sharp Angle | Only used where the original gives no information: flat shaded models, or models already broken by an earlier merge |
| Keep Existing Sharp Edges | Leaves edges that were already marked sharp untouched |
| Fix Normals | Makes the faces point the right way |
| Clear Custom Normals | Turn off to keep the original shading exactly, but the model gets harder to edit later |
| Remove Duplicate Faces | Turn off for models that are double sided on purpose, such as cloth and hair |
| Remove Inner Walls | Removes the face left between two stacked parts |
| Add Weighted Normal | Adds a modifier that makes large flat surfaces look cleaner |

## Selection Tool

### Similar Selection

![Similar Selection](images/selection.png)

1. In Edit Mode, select a face of the part, or the exact faces, edges or vertices you want
2. Click **Similar Selection** in the panel, or at the bottom of the **Shift + G** menu
3. Adjust the settings in the box at the bottom left if needed

| Setting | What it does |
|---|---|
| Area | On: only parts with the same shape and size. Off: every part with the same structure, even if the size differs |
| Tolerance | How much the size may differ. Lower it to tell apart parts of slightly different thickness. Exact copies are found at any value |
| By UV Island | Compares UV islands instead of connected parts |
| Within Same Part | Also selects matching places on the selected part itself, like the opposite end of a bar. Done by itself when no other similar part is found. Has no effect when Vertex, Edge and Face are all on |
| Vertex, Edge, Face | All three on: selects whole parts. Otherwise: selects only what you had selected, on every similar part |

### Interior Selection

![Interior Selection](images/interior.png)

1. Enter Edit Mode on the object that has the hidden faces. Nothing has to be selected
2. Click **Interior Selection** in the panel, or at the bottom of the **Shift + G** menu
3. Check the result, then delete it with **X > Faces**

| Setting | What it does |
|---|---|
| Enclosure | How much a face must be surrounded to count as inside. Lower it if hidden faces are missed, raise it if visible faces get selected |
| Include Partly Inside | Also selects faces cut by the outer part. Deleting those can leave visible holes |
| Use Other Objects | Also checks against the other visible objects. Turn off to use only the objects being edited |

## Known limits

**Merge Tool**
- Works on the whole object, even in Edit Mode
- Does not join intersecting parts into one body, use Boolean for that
- Cannot bring back details that collapsed in an earlier merge

**Selection Tool**
- On an unmerged model a part can be made of loose faces and get selected only partly, so use the Merge Tool first
- With only Vertex or Edge on, Blender also fills faces whose corners or edges are all selected
- Complex parts may still be skipped or matched slightly off. The number of skipped parts is shown at the bottom
- Interior Selection does not count the hollow of a body that has its own inner walls as inside
- If the body is open, faces inside it can still be seen through the opening, so check before deleting
- Interior Selection can take a minute on objects with well over 100,000 faces

## License

[GPL-3.0-or-later](LICENSE) © 2026 [Laconleth](https://github.com/Laconleth)
