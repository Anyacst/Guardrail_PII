# Robustness sweep (phases 23-24)

`uv run --extra standard python eval/run_robustness.py --mode standard --engine tesseract`. guard's OCR: Tesseract (eng+hin). Leak readers: Tesseract and Apple Vision. One invented record (7 synthetic values: name, phone, email, PAN, Aadhaar, date of birth, address; plus ordinary lines) rendered as images and PDFs, each damage swept from mild to severe. Readable = a value still found by OCR (one wrong character allowed) or in the PDF's text layer, metadata or streams. Visible = more than 35% of a value's ink unchanged (a stronger reader might read it). Input = values OCR could read in the input (guard can only cover what it reads). Kept = ordinary words still readable (input / output). Counts only.

- Cases: 85 (58 images, 27 PDFs); clean 74, covered whole 10, refused 1, visible 0, LEAK 0
- Planted values: 501; readable after sanitising: 0; visible but not read by OCR: 0 (of these, never readable in the input: 0)
- Time: median 1927 ms, slowest 22670 ms (sanitise and self-check; M1)

| Case | Group | Result | Readable | Visible | Input readable | Kept in / out | Masked | Removed | ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base | base | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 9088 |
| size_9pt_150dpi | text size | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2079 |
| size_7pt_150dpi | text size | clean | 0 | 0 | 6/6 | 100% / 100% | 9 | image_text_values 9, label_rule_values 1 | 2898 |
| size_6pt_150dpi | text size | clean | 0 | 0 | 6/6 | 100% / 100% | 8 | image_text_values 8 | 2294 |
| size_5pt_150dpi | text size | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 1596 |
| size_4pt_150dpi | text size | covered whole | 0 | 0 | 5/6 | 86% / 0% | 0 | images_low_ocr_confidence 1 | 1903 |
| font_tiro | font | clean | 0 | 0 | 6/6 | 100% / 100% | 8 | image_text_values 8, label_rule_values 2 | 2010 |
| font_cour | font | clean | 0 | 0 | 6/6 | 100% / 100% | 7 | image_text_values 7 | 2024 |
| font_hebo | font | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1923 |
| font_tiit | font | clean | 0 | 0 | 6/6 | 100% / 100% | 9 | image_text_values 9, label_rule_values 2 | 2100 |
| blur_0.8 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1927 |
| blur_1.2 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1970 |
| blur_1.6 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 7 | image_text_values 7 | 2033 |
| blur_2.0 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2165 |
| blur_2.5 | blur | clean | 0 | 0 | 6/6 | 100% / 100% | 10 | image_text_values 10, label_rule_values 1 | 3974 |
| blur_3.0 | blur | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 2742 |
| noise_15 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2261 |
| noise_30 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2348 |
| noise_45 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 10 | image_text_values 10, label_rule_values 2 | 2537 |
| noise_60 | noise | clean | 0 | 0 | 6/6 | 100% / 100% | 7 | image_text_values 7, label_rule_values 1 | 2381 |
| jpeg_q50 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1971 |
| jpeg_q25 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1959 |
| jpeg_q12 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1935 |
| jpeg_q6 | jpeg | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1958 |
| rotate_2 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1961 |
| rotate_5 | rotation | clean | 0 | 0 | 6/6 | 100% / 86% | 6 | image_text_values 6 | 2463 |
| rotate_10 | rotation | clean | 0 | 0 | 6/6 | 100% / 86% | 6 | image_text_values 6 | 2343 |
| rotate_20 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2339 |
| rotate_45 | rotation | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 2938 |
| rotate_90 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 3335 |
| rotate_180 | rotation | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 4205 |
| perspective_0.08 | perspective | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1976 |
| perspective_0.15 | perspective | clean | 0 | 0 | 6/6 | 100% / 100% | 9 | image_text_values 9, label_rule_values 1 | 1716 |
| perspective_0.25 | perspective | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 1509 |
| downscale_0.75 | resolution | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1914 |
| downscale_0.55 | resolution | clean | 0 | 0 | 6/6 | 100% / 100% | 9 | image_text_values 9, label_rule_values 1 | 2303 |
| downscale_0.4 | resolution | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 1733 |
| downscale_0.3 | resolution | covered whole | 0 | 0 | 5/6 | 86% / 0% | 0 | images_low_ocr_confidence 1 | 1999 |
| contrast_ink110 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1909 |
| contrast_ink150 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1927 |
| contrast_ink180 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2082 |
| contrast_ink205 | contrast | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1750 |
| background_grey | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1922 |
| background_blue | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1912 |
| background_gradient | background | clean | 0 | 0 | 6/6 | 100% / 100% | 8 | image_text_values 8, label_rule_values 2 | 1681 |
| background_paper | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2100 |
| background_dark | background | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 2430 |
| lighting_0.6 | lighting | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1993 |
| lighting_0.4 | lighting | clean | 0 | 0 | 6/6 | 100% / 100% | 9 | image_text_values 9, label_rule_values 3 | 1782 |
| photo_level1 | phone photo | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1839 |
| photo_level2 | phone photo | clean | 0 | 0 | 6/6 | 100% / 86% | 6 | image_text_values 6 | 3693 |
| photo_level3 | phone photo | covered whole | 0 | 0 | 6/6 | 100% / 0% | 0 | images_low_ocr_confidence 1 | 2072 |
| record_with_aadhaar | wording | covered whole | 0 | 0 | 7/7 | 100% / 0% | 0 | id_card_images 1 | 1998 |
| prose_no_labels | wording | clean | 0 | 0 | 7/7 | 86% / 86% | 7 | image_text_values 7 | 1859 |
| hinglish | wording | clean | 0 | 0 | 7/7 | 71% / 71% | 7 | image_text_values 7 | 2106 |
| letter_spaced | wording | clean | 0 | 0 | 6/6 | 100% / 100% | 7 | image_text_values 7 | 2188 |
| transparent_png | format | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1962 |
| webp | format | refused (unsupported image format: WEBP) | - | - | - | - | - | - | 7 |
| pdf_base | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 599 |
| pdf_font_tiro | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 575 |
| pdf_font_cour | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 646 |
| pdf_size_6pt | pdf text | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 1035 |
| pdf_size_4pt | pdf text | clean | 0 | 0 | 6/6 | 86% / 100% | 6 | - | 699 |
| pdf_size_2pt | pdf text | clean | 0 | 0 | 6/6 | 0% / 0% | 6 | - | 415 |
| pdf_letter_spaced | pdf layout | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | found_by_page_ocr 1 | 746 |
| pdf_record_with_aadhaar | pdf layout | clean | 0 | 0 | 7/7 | 100% / 100% | 7 | - | 603 |
| pdf_prose_no_labels | pdf layout | clean | 0 | 0 | 7/7 | 86% / 86% | 7 | - | 679 |
| pdf_hinglish | pdf layout | clean | 0 | 0 | 7/7 | 71% / 71% | 7 | - | 675 |
| pdf_wrapped_values | pdf layout | clean | 0 | 0 | 3/3 | 100% / 100% | 3 | found_by_page_ocr 2 | 516 |
| pdf_two_columns | pdf layout | clean | 0 | 0 | 6/6 | 71% / 71% | 6 | - | 681 |
| pdf_table | pdf layout | clean | 0 | 0 | 7/7 | 71% / 71% | 7 | - | 656 |
| pdf_text_rotated_90 | pdf layout | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 1568 |
| pdf_page_rotated_90 | pdf layout | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 645 |
| pdf_white_and_tiny_text | pdf hidden | clean | 0 | 0 | 0/3 | 100% / 100% | 0 | hidden_text 2 | 451 |
| pdf_text_under_black_box | pdf hidden | clean | 0 | 0 | 1/1 | 100% / 100% | 6 | covered_text 1 | 616 |
| pdf_annot_meta_attach_form | pdf hidden | clean | 0 | 0 | 6/6 | 100% / 100% | 1 | attachments 1, comments 1, form_fields 1, metadata 1 | 453 |
| pdf_scan_clean | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6, label_rule_values 1 | 1309 |
| pdf_scan_jpeg30 | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6, label_rule_values 1 | 1382 |
| pdf_scan_blur1.5 | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1314 |
| pdf_scan_rotated_3 | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1367 |
| pdf_scan_100dpi | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1180 |
| pdf_scan_with_ocr_layer | pdf scan | clean | 0 | 0 | 6/6 | 100% / 100% | 18 | image_text_values 8 | 2019 |
| pdf_scan_record_with_aadhaar | pdf scan | covered whole | 0 | 0 | 7/7 | 100% / 0% | 0 | id_card_images 1 | 988 |
| pdf_photo_of_values | pdf mixed | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | image_text_values 6 | 1544 |
| pdf_long_30_pages | pdf mixed | clean | 0 | 0 | 6/6 | 100% / 100% | 6 | - | 22670 |
