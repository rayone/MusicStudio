## Instructions for the coding agent

Implement local anime-style cover generation for MP3 files on Apple Silicon using **Z-Image-Turbo through MFLUX**. This is an open-source research project. The feature takes an audio file as input, derives an image prompt from **that file’s metadata**, generates a square illustration, and lets the user save it as the file’s ID3 front cover.

### 1. Obtain and run the model

Use **`filipstrand/Z-Image-Turbo-mflux-4bit`** as the default checkpoint. It is the pre-quantized MLX version used in the MFLUX documentation. The upstream model is **`Tongyi-MAI/Z-Image-Turbo`**. Download the weights on first use, reuse the local cache, and display download progress separately from generation. Record the resolved model revision and pin the MFLUX version used for validation. [github.com](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/z_image/README.md?utm_source=chatgpt.com)

- [Download the MLX checkpoint](https://huggingface.co/filipstrand/Z-Image-Turbo-mflux-4bit)
- [Upstream model card](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo)
- [MFLUX implementation and Python API](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/z_image/README.md)

Use **1024 × 1024**, **9 steps**, and an explicit seed. Omit negative prompts and use the Turbo pipeline’s default guidance. For a batch, load the model once and reuse it across tracks. The documented Python interface provides `ZImageTurboCommand.load(...)` and `ZImageTurboCommand.generate(...)`. Run inference in a background worker outside the playback and UI threads. [github.com](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/z_image/README.md?utm_source=chatgpt.com)

### 2. Build the prompt from the selected file’s metadata

Implement the prompt builder as a separate, testable function. Its input is a snapshot of the selected file’s tags. Its output is the exact positive prompt passed to the model. Use the project’s existing tag reader and normalize ID3v2.3 and v2.4 fields into the following inputs. [id3.org](https://id3.org/id3v2.3.0?utm_source=chatgpt.com)

Build one coherent scene from the data available that made the song. Keep art direction short: **square anime cover illustration, one clear focal point, readable at thumbnail size, artwork without lettering**. Everything track-specific must be traceable to a tag or be a reasonable visual interpretation of it. Keep tag values and visual interpretations separate in the implementation so the prompt can be inspected and tested.


**Resulting prompt**

> Square anime cover illustration. From the dark shoreline, a single lit ferry crosses a rain-softened harbour. Its cabin windows cast a narrow amber reflection across the blue-grey water. A wide, still composition with soft painted backgrounds and one clear silhouette that reads at thumbnail size. Artwork without lettering.

**Sparse metadata behaviour:** A meaningful title is enough to generate a cover. If the title is generic, use any informative genre, mood, or descriptive tags. If the file contains no useful creative metadata, return **“Insufficient metadata to generate a cover”** and identify which fields could help. Never silently substitute another track’s tags, a filename, or a stock scene.

### 3. Preview and embed the cover

Add **Generate Cover** to the selected track’s actions. Show the generated artwork and the exact prompt. **Regenerate** keeps the metadata-derived prompt and changes the seed. **Save as Front Cover** performs the file write. Before saving, verify that the selected file still matches the recording used to generate the preview.

Encode the result as JPEG and write it through the existing tag-writing path as an **ID3 `APIC` frame**, picture type **`0x03` (front cover)**, MIME type **`image/jpeg`**. Preserve unrelated tags, other picture types, and the tag version for existing v2.3/v2.4 files. Handle an existing front cover explicitly so repeated saves produce a single intended front cover. Use the existing audio-payload verification, and refresh the displayed thumbnail after a successful write. [id3.org](https://id3.org/id3v2.3.0?utm_source=chatgpt.com)

### 4. Verify the implementation

- Use two tagged MP3 fixtures with clearly different musical descriptions. Confirm that changing the metadata changes the actual prompt sent to the model.
- Generate a cover from a title-only file. Verify that a file with no useful tags returns the specified message without starting inference.
- On Apple Silicon, generate and preview a real **1024 × 1024** cover. Record the checkpoint revision, MFLUX version, seed, and warm generation time.
- Save to a **copy** of a tagged MP3. Reopen it with an independent tag reader and confirm that the JPEG is the front cover, other artwork and tags survive, and the audio-payload hash is identical.
- Cancel generation and simulate a failed save. In both cases, verify that the original file remains intact.
