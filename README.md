# VOX PRINT Skill

A portable Agent Skill for adding restrained VOX-inspired editorial halftone and print texture to photographs.

## Contents

- `SKILL.md` — agent instructions and workflow
- `scripts/process_photo.py` — local image processor
- `requirements.txt` — Python dependencies

## Install dependencies

```bash
python -m pip install -r requirements.txt
```

## Process one photo

```bash
python scripts/process_photo.py ./photo.jpg --preset vox-editorial --compare
```

## Process a folder

```bash
python scripts/process_photo.py ./photos --output-dir ./processed --preset vox-editorial
```

## Monochrome newsprint

```bash
python scripts/process_photo.py ./photo.jpg --preset newsprint --compare
```

The original image is never overwritten. Output is PNG by default.
