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

## Opening documents and editing parts (synchronous parts, Solid Edge 2024)

**`Documents.Open` returns an object without the document's members.**
Right after an open, `doc.Models` or `doc.RefPlanes` raised "Open.Models" (no such attribute), and `se inspect`
reported a part with no features. *Workaround:* after `Open`, take the document from `app.Documents` by its
`FullName` once it is listed there, check `Models.Count >= 1` (`Occurrences.Count` for an assembly), and close and
reopen it otherwise (`open_doc`).

**"Call was rejected by callee" right after writing a file.**
After `SaveAsMirrorPart` (and sometimes after `Open`) Solid Edge is busy for a few seconds; calls fail with
`RPC_E_CALL_REJECTED`, and late-bound attribute lookups fail with a plain `AttributeError`. *Workaround:* retry
calls that fail with "rejected", and after writing a file wait until `Models.Item(1).Body.GetRange()` answers.

**Deleting a sketch can take its plane with it.**
A profile made on a new parallel plane only to read its frame, then deleted, left the plane "not connected to
server". *Workaround:* find where a parallel plane sits from `RefPlane.GetRootPoint()` instead.

**`AddParallelByDistance` picks its side with a flag, not the sign.**
*Workaround:* make the plane, read its root point, and try the other "normal side" value if it went the wrong way.
Map sketch points through the profile's own frame (`Convert2DCoordinate` at (0, 0), (0.01, 0) and (0, 0.01)) rather
than assuming which way the plane's u and v point.

**The countersink hole fails.**
`Holes.AddSync` with hole data from `HoleDataCollection.Add(igCountersinkHole, ...)` raised `E_FAIL` on these parts.
*Workaround:* cut the hole, then revolve a triangle about the hole axis (`Profile.SetAxisOfRevolution` on the
triangle's edge that lies on the axis, `RevolvedCutouts.AddFiniteSync(profile, axis, 1, side, 2π)`) on a plane through
the axis; check the volume removed against the cone's.

**A round takes only the first edge of a list.**
`Rounds.Add(1, (edge_list,), (r,), ...)` rounded one edge. *Workaround:* one edge set per edge:
`Rounds.Add(n, tuple(edges), (r,) * n, False, False, False, False)`. `Chamfers.AddEqualSetback(n, tuple(edges), d)`
takes them all.

**`Edge.GeometryForm` doesn't tell lines from circles.**
Every edge of a block with a hole reported 2. *Workaround:* an edge is straight when its length
(`GetParamExtents`, `GetLengthAtParam`) equals the distance between its end points (`GetEndPoints`).

**Nothing can be added to a body after a body mirror.**
After `Model.MirrorParts.Add(plane)` (a MirrorBody, which keeps the original), every later cut, pad, round and mirror
failed with `E_FAIL`, also after saving and reopening; deleting the MirrorBody broke the model. A MirrorBody isn't
listed in `DesignEdgebarFeatures` (it is in `Model.MirrorParts`). *Workaround:* make the mirror the last change; make
symmetric holes and cuts as their own features at the mirrored position instead.

**A body mirror fills one-sided holes.**
The mirror image is added as a union, so on a part that crosses the mirror plane a hole on one side is filled by the
other half's material. Mirroring a half or a corner that sits on one side of the plane is fine.

**`Body.Volume` can be stale after a mirror.**
*Workaround:* `Body.ComputePhysicalProperties(1.0, 0.99)` returns the current volume first.

**`SaveAsMirrorPart` writes the opposite hand.**
`Models.SaveAsMirrorPart(path, plane, False, 0, ())` writes a mirrored copy as a separate part and leaves the open
document as it was.
