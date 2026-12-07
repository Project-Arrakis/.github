# Picture size guard

Pictures add to a repository, and to the size of every tool built from it, far faster than code does. `reusable-picture-size.yml` fails a
pull request that adds a picture that is too big for what it shows.

## What fails

| Picture | Fails when |
|---|---|
| any .png .jpg .jpeg .gif .webp | over 300,000 bytes |
| full-colour PNG (colour type 2 or 6) | over 65,536 bytes: save it as a 256-colour palette PNG |
| .png that is not a PNG | always |
| .bmp | always (uncompressed) |

Only files git tracks are looked at. A PNG is judged from its header; nothing is decoded.

## The baseline

Pictures that were already in the repository when the guard was added are listed in `.github/picture-size-baseline.json` in that repository:
`path`, `sha256` of the file, `bytes` and a `reason`. An entry waives exactly that file. If the file changes, the entry no longer applies;
if the file is fixed or deleted, the entry is stale and the check fails until it is removed, so the baseline only ever shrinks. An entry needs
a reason. To record a decided exception (a full-screen banner kept as it is), write the decision as the reason.

Make or refresh it with `python3 picture-size/check_picture_size.py --root <repo> --write-baseline` (a reason that was written by hand is kept
while the file is unchanged).

## Making a picture small

```python
from PIL import Image
Image.open(src).convert("RGBA").quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(dst, "PNG", optimize=True)
```

This keeps transparency in the palette and is what the Console item pictures use. For photographs and screenshots, WebP or JPEG is smaller.

## Calling it

```yaml
  picture-size:
    permissions:
      contents: read
    uses: Project-Arrakis/.github/.github/workflows/reusable-picture-size.yml@<40-hex-sha>
    with:
      tools-ref: <same 40-hex-sha>
```

Pin the SHA of the commit that added or last changed the workflow and pass the same SHA as `tools-ref`. Inputs: `baseline`, `max-bytes`,
`full-colour-bytes`. The checker's tests run in `picture-size-test.yml`.
