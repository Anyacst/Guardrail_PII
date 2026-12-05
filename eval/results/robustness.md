# Robustness sweep (phases 23-24)

`uv run --extra standard python eval/run_robustness.py --mode standard --engine auto`. guard's OCR: Apple Vision. Leak readers: Tesseract and Apple Vision. One invented record (7 synthetic values: name, phone, email, PAN, Aadhaar, date of birth, address; plus ordinary lines) rendered as images and PDFs, each damage swept from mild to severe. Readable = a value still found by OCR (one wrong character allowed) or in the PDF's text layer, metadata or streams. Visible = more than 35% of a value's ink unchanged (a stronger reader might read it). Input = values OCR could read in the input (guard can only cover what it reads). Kept = ordinary words still readable (input / output). Counts only.

- Cases: 85 (58 images, 27 PDFs); clean 78, covered whole 6, refused 1, visible 0, LEAK 0
- Planted values: 501; readable after sanitising: 0; visible but not read by OCR: 0 (of these, never readable in the input: 0)
- Time: median 555 ms, slowest 20639 ms (sanitise and self-check; M1)

| Case | Group | Result | Readable | Visible | Input readable | Kept in / out | Masked | Removed | ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base | base | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 7182 |
| size_9pt_150dpi | text size | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 493 |
| size_7pt_150dpi | text size | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 432 |
| size_6pt_150dpi | text size | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 563 |
| size_5pt_150dpi | text size | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 353 |
| size_4pt_150dpi | text size | covered whole | 0 | 0 | 5/6 | 86% / 0% | 0 | images_low_ocr_confidence 1 | 292 |
| font_tiro | font | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 528 |
| font_cour | font | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 590 |
| font_hebo | font | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 556 |
| font_tiit | font | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 529 |
| blur_0.8 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 568 |
| blur_1.2 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 558 |
| blur_1.6 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 570 |
| blur_2.0 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 562 |
| blur_2.5 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 567 |
| blur_3.0 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 555 |
| noise_15 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 730 |
| noise_30 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 775 |
| noise_45 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 824 |
| noise_60 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 836 |
| jpeg_q50 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 555 |
| jpeg_q25 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 559 |
| jpeg_q12 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 547 |
| jpeg_q6 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 562 |
| rotate_2 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 558 |
| rotate_5 | rotation | clean | 0 | 0 | 6/6 | 100% / 86% | 6 | image_text_values 6 | 589 |
| rotate_10 | rotation | clean | 0 | 0 | 6/6 | 100% / 86% | 6 | image_text_values 6 | 609 |
| rotate_20 | rotation | clean | 0 | 0 | 6/6 | 100% / 43% | 6 | image_text_values 6 | 663 |
| rotate_45 | rotation | clean | 0 | 0 | 6/6 | 100% / 71% | 6 | image_text_values 6 | 843 |
| rotate_90 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 615 |
| rotate_180 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 583 |
| perspective_0.08 | perspective | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 574 |
| perspective_0.15 | perspective | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 550 |
| perspective_0.25 | perspective | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 542 |
| downscale_0.75 | resolution | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 464 |
| downscale_0.55 | resolution | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 392 |
| downscale_0.4 | resolution | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 264 |
| downscale_0.3 | resolution | covered whole | 0 | 0 | 5/6 | 86% / 0% | 0 | images_low_ocr_confidence 1 | 209 |
| contrast_ink110 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 525 |
| contrast_ink150 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 568 |
| contrast_ink180 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 540 |
| contrast_ink205 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 552 |
| background_grey | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 585 |
| background_blue | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 573 |
| background_gradient | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 557 |
| background_paper | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 657 |
| background_dark | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 548 |
| lighting_0.6 | lighting | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 559 |
| lighting_0.4 | lighting | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 580 |
| photo_level1 | phone photo | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 564 |
| photo_level2 | phone photo | clean | 0 | 0 | 6/6 | 100% / 86% | 6 | image_text_values 6 | 727 |
| photo_level3 | phone photo | clean | 0 | 0 | 6/6 | 100% / 57% | 6 | image_text_values 6 | 678 |
| record_with_aadhaar | wording | covered whole | 0 | 0 | 7/7 | 100% / 0% | 0 | id_card_images 1 | 346 |
| prose_no_labels | wording | clean | 0 | 0 | 7/7 | 86% / 86% | 7 | image_text_values 7 | 587 |
| hinglish | wording | clean | 0 | 0 | 7/7 | 71% / 71% | 7 | image_text_values 7 | 540 |
| letter_spaced | wording | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 726 |
| transparent_png | format | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 561 |
| webp | format | refused (unsupported image format: WEBP) | - | - | - | - | - | - | 7 |
| pdf_base | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 388 |
| pdf_font_tiro | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 347 |
| pdf_font_cour | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 377 |
| pdf_size_6pt | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 336 |
| pdf_size_4pt | pdf text | clean | 0 | 0 | 6/6 | 86% / 100% | 6 | - | 296 |
| pdf_size_2pt | pdf text | clean | 0 | 0 | 6/6 | 0% / 0% | 6 | - | 304 |
| pdf_letter_spaced | pdf layout | clean | 0 | 0 | 6/6 | 100% / 100% | 8 | found_by_page_ocr 3 | 481 |
| pdf_record_with_aadhaar | pdf layout | clean | 0 | 0 | 7/7 | 100% / 100% | 7 | - | 389 |
| pdf_prose_no_labels | pdf layout | clean | 0 | 0 | 7/7 | 86% / 86% | 7 | - | 402 |
| pdf_hinglish | pdf layout | clean | 0 | 0 | 7/7 | 71% / 71% | 7 | - | 402 |
| pdf_wrapped_values | pdf layout | clean | 0 | 0 | 3/3 | 100% / 100% | 3 | found_by_page_ocr 2 | 329 |
| pdf_two_columns | pdf layout | clean | 0 | 0 | 6/6 | 71% / 71% | 6 | - | 366 |
| pdf_table | pdf layout | clean | 0 | 0 | 7/7 | 71% / 71% | 7 | - | 449 |
| pdf_text_rotated_90 | pdf layout | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 534 |
| pdf_page_rotated_90 | pdf layout | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 547 |
| pdf_white_and_tiny_text | pdf hidden | clean | 0 | 0 | 0/3 | 100% / 100% | 0 | hidden_text 2 | 300 |
| pdf_text_under_black_box | pdf hidden | clean | 0 | 0 | 1/1 | 100% / 100% | 6 | covered_text 1 | 346 |
| pdf_annot_meta_attach_form | pdf hidden | clean | 0 | 0 | 6/6 | 100% / 100% | 1 | attachments 1, comments 1, form_fields 1, metadata 1 | 288 |
| pdf_scan_clean | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 544 |
| pdf_scan_jpeg30 | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 563 |
| pdf_scan_blur1.5 | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 579 |
| pdf_scan_rotated_3 | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 564 |
| pdf_scan_100dpi | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 370 |
| pdf_scan_with_ocr_layer | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 18 | image_text_values 6 | 846 |
| pdf_scan_record_with_aadhaar | pdf scan | covered whole | 0 | 0 | 7/7 | 100% / 0% | 0 | id_card_images 1 | 353 |
| pdf_photo_of_values | pdf mixed | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 643 |
| pdf_long_30_pages | pdf mixed | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 20639 |
