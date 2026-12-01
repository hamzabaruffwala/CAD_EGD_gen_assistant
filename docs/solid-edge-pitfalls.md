# Solid Edge API pitfalls and workarounds

Collected while generating and revising a 24-sheet drawing set through the Solid Edge COM API (Solid Edge
2024, Windows 11, driven from PowerShell 5.1 and later Python). Each entry gives the symptom, what we found and
the workaround that worked. Corrections and additions for other versions are very welcome.

## Files and sessions

**Editing properties of many parts in one session fails after the first file.**
Opening part after part in one Solid Edge instance to change their properties worked for the first file and
then failed intermittently. *Workaround:* use the `SolidEdge.FileProperties` component
(`Open(path)`, `Item(set).Item(name).Value`, `Save()`, `Close()`). It does not start Solid Edge, is fast and
was fully reliable. This is what `SolidEdgeAdapter.write_part_props` does.

**Long batch jobs become unstable.**
*Workaround:* start a fresh Solid Edge instance for each draft file, close it afterwards, and retry
`Documents.Open` once or twice with a short pause; the first attempt after a restart sometimes fails.

## Parts lists

**Overriding a parts-list cell value does not stick.**
Setting a cell's value (for example the quantity of an opposite-hand part) appears to work, then reverts when
the list updates. *Workaround:* set the quantity in the model instead (`Occurrence.Quantity` in the assembly),
so the parts list reports the right number on its own. This toolkit's BOM rule merges `<name>_mir<n>` parts
into `<name>` for the same reason.

**There is no `Range` on a parts list.**
To find the space a parts list occupies, estimate it from its columns and rows instead.

**Changing parts-list text size.**
The route that worked: create a character style (`TextCharStyles.Add`, set `TextSize`), a text style using it
(`TextStyles.Add`), and a table style (`TableStyles.Add`) whose `DataTextStyle` and `HeaderTextStyle` point at
it; then assign the table style to the parts list (`PartsList.TableStyle`).

**Columns clip long text.**
Column widths do not grow with the text. *Workaround:* estimate each column from its longest entry
(estimated text width x 1.08 + 3.6 mm padding was a good fit at 4.5 mm text) and move the list left if the
wider table would cross the border.

## Text, dimensions and balloons

**Changing a text box's size has no effect.**
*Workaround:* select all the text first, `TextEdit.SetSelect(0, len, 0)`, then set `TextSize`. Re-place the
box afterwards because its extent changes.

**Replacing a text box's text wraps it mid-word ("FRON T VIEW").**
Setting `.Text` keeps the box's old width. *Workaround:* set `Width` from an estimate of the new text length,
then correct it from `ActualTextLength`.

**Dimension text size.**
Either change the height in the drawing's `DimensionStyles` (affects every dimension using the style) or set
`TextScale` on individual dimensions.

**Balloon text size.**
The balloon style's height is small (0.003175 m, i.e. 1/8 in); use the balloon's `TextScale` to enlarge it.

**Balloons cannot be moved from the API.**
`Balloon.Move` and `SetKeyPoint` failed with `RPC_E_SERVERFAULT`. *Workaround:* place balloons well from the
start (leave margin around exploded views) and report any that land off the sheet for a manual nudge.

## Views and layout

**A drawing view's `Range` includes a margin.**
The returned box is larger than the geometry by a constant amount. *Workaround:* measure at two scales and
solve for the true size and the margin.

**Fitting an exploded view next to a BOM.**
Bounding boxes of the whole view are far too pessimistic. *Workaround:* project each occurrence's box corners
to the sheet (`ModelToView`, then `ViewToSheet`), take the convex hull per occurrence, and use a
separating-axis test against the BOM and notes rectangles while choosing scale and position.

## PowerShell (one reason the toolkit is in Python)

* Variable names are case-insensitive: `$B` and `$b`, `$L` and `$l` are the same variable.
* Aliases win over functions with the same name.
* A function returning a one-element array returns the element instead.

## Getting drawings into Word as vector graphics

* Exported PDFs embedded as OLE objects show only an icon in Word.
* SVG keeps the drawing vector: convert the PDF page to SVG (for example `pdftocairo -svg`), expand `<use>`
  glyph references, round coordinates to shrink the file, and insert it as an SVG picture with a PNG fallback
  (`asvg:svgBlip`, extension URI `{96DAC541-7B7A-43D3-8B79-37D633B846F1}`). Word displays the SVG and older
  readers fall back to the PNG.
* Word may re-save media uncompressed; recompress the `.docx` (ZIP deflate, level 9) if size matters.
