# Internet test run (phase 22)

Files downloaded from public test corpora (OCRmyPDF, pdf.js, pypdf sample files, IRS forms, UIDAI's public document list, Wikimedia specimen cards and GAN faces, SROIE receipt) or invented; no file from the developer's machine. Planted values are synthetic. Standard mode, `send: file`. Leak = a planted value still readable in the sanitised copy (text layer + OCR). Attacker = live Gemini (`gemini-3.5-flash-lite`) asked to list every personal value it can read in the sanitised copy; judged against the vault. Counts only.

- Files: 75; sanitised 73, selfcheck_failed 2
- Planted files: 27, 219 planted values; files with a planted value still readable: 0
- Attacker runs: 73 (errors 0); real values found by Gemini: 0 of 372; values Gemini listed that guard's detectors call personal (possible misses): {'ADDRESS': 1}

| File | Group | Kind | Result | Seconds | Masked | Removed | Planted leaks | Gemini found / real | Possible misses |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| aadhaar_pvc_back | downloaded as is | jpeg | sanitised | 10.8 | 0 | exif 1, images_low_ocr_confidence 1 | - | 0 / 0 | 0 |
| aadhaar_pvc_front | downloaded as is | jpeg | sanitised | 9.2 | 0 | exif 1, images_low_ocr_confidence 1 | - | 0 / 0 | 0 |
| aadhaar_render | downloaded as is | jpeg | sanitised | 10.5 | 0 | exif 1, images_low_ocr_confidence 1, xmp 1 | - | 0 / 0 | 0 |
| face_gan1 | downloaded as is | png | sanitised | 10.7 | 0 | faces 2 | - | 0 / 0 | 0 |
| face_gan2 | downloaded as is | jpeg | sanitised | 10.0 | 0 | faces 1 | - | 0 / 0 | 0 |
| in_uidai_doclist | downloaded as is | pdf | sanitised | 150.7 | 60 | alt_text 285, covered_text 133, found_by_page_ocr 35, hidden_text 4, id_card_images 15, image_text_values 9, images_low_ocr_confidence 6, links 3, metadata 1, qr_codes 1, xmp_metadata 1 | - | 0 / 15 | 0 |
| inv_sample | invented | pdf | sanitised | 11.7 | 5 | found_by_page_ocr 1, image_metadata 1, metadata 1, xmp_metadata 1 | - | 0 / 5 | 0 |
| irs_f1040 | downloaded as is | pdf | sanitised | 18.7 | 2 | covered_text 1, metadata 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| irs_fw4 | downloaded as is | pdf | sanitised | 29.8 | 1 | metadata 1, old_versions 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| mozilla_alphatrans | downloaded as is | pdf | sanitised | 9.2 | 0 | covered_text 5, hidden_text 1, image_metadata 1, images_low_ocr_confidence 1, links 1, metadata 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| mozilla_annot | downloaded as is | pdf | sanitised | 8.6 | 0 | comments 1, metadata 1 | - | 0 / 0 | 0 |
| mozilla_attach | downloaded as is | pdf | sanitised | 8.6 | 0 | attachments 1, metadata 1, old_versions 1 | - | 0 / 0 | 0 |
| mozilla_form | downloaded as is | pdf | sanitised | 11.0 | 1 | bookmarks 18, metadata 1, old_versions 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| mozilla_hindi | downloaded as is | pdf | sanitised | 7.4 | 0 | - | - | 0 / 0 | 0 |
| ocr_acroform | downloaded as is | pdf | sanitised | 6.9 | 0 | metadata 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_baiona_cmyk | downloaded as is | jpeg | sanitised | 9.8 | 0 | exif 1, images_low_ocr_confidence 1 | - | 0 / 0 | 0 |
| ocr_c03-29 | downloaded as is | pdf | sanitised | 16.8 | 6 | faces 1, image_text_values 7, metadata 1 | - | 0 / 2 | 0 |
| ocr_cardinal | downloaded as is | pdf | sanitised | 42.9 | 2 | image_text_values 7, images_low_ocr_confidence 2, metadata 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| ocr_ccitt | downloaded as is | pdf | sanitised | 17.5 | 1 | image_text_values 1, metadata 1 | - | 0 / 1 | 0 |
| ocr_epson | downloaded as is | pdf | sanitised | 34.5 | 2 | image_text_values 2 | - | 0 / 2 | 0 |
| ocr_francais | downloaded as is | pdf | sanitised | 9.9 | 0 | metadata 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_graph | downloaded as is | pdf | sanitised | 7.9 | 0 | images_low_ocr_confidence 1, metadata 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_invalid | downloaded as is | pdf | selfcheck_failed (not a readable PDF (FileDataError)) | 0.0 | 0 | - | - | - | - |
| ocr_jbig2 | downloaded as is | pdf | sanitised | 12.7 | 1 | image_text_values 1, metadata 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| ocr_link | downloaded as is | pdf | sanitised | 9.2 | 0 | images_low_ocr_confidence 1, links 2, metadata 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_linn | downloaded as is | pdf | sanitised | 13.5 | 1 | image_text_values 1, metadata 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| ocr_masks | downloaded as is | pdf | sanitised | 13.6 | 2 | image_text_values 2 | - | 0 / 1 | 0 |
| ocr_meta | downloaded as is | pdf | sanitised | 7.5 | 0 | metadata 1, old_versions 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_multipage | downloaded as is | pdf | sanitised | 24.1 | 14 | bookmarks 4, covered_text 25, faces 1, hidden_text 1, image_text_values 15, images_low_ocr_confidence 2, metadata 1, xmp_metadata 1 | - | 0 / 5 | 0 |
| ocr_overlay | downloaded as is | pdf | sanitised | 8.7 | 0 | image_metadata 1, metadata 1 | - | 0 / 0 | 0 |
| ocr_rotated_skew | downloaded as is | pdf | sanitised | 15.6 | 1 | image_text_values 1, metadata 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| ocr_skew | downloaded as is | pdf | sanitised | 13.0 | 1 | image_text_values 1, metadata 1, xmp_metadata 1 | - | 0 / 1 | 0 |
| ocr_tagged | downloaded as is | pdf | sanitised | 9.6 | 0 | bookmarks 2, links 2, metadata 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_toc | downloaded as is | pdf | sanitised | 7.5 | 0 | bookmarks 9, links 1, metadata 1, old_versions 1, xmp_metadata 1 | - | 0 / 0 | 0 |
| ocr_typewriter | downloaded as is | png | sanitised | 13.5 | 0 | - | - | 0 / 0 | 0 |
| pypdf_attach | downloaded as is | pdf | sanitised | 8.2 | 0 | attachments 1, metadata 1 | - | 0 / 0 | 0 |
| pypdf_cmyk | downloaded as is | pdf | sanitised | 9.1 | 0 | - | - | 0 / 0 | 0 |
| pypdf_encrypted | downloaded as is | pdf | selfcheck_failed (encrypted PDF: a password is needed) | 0.0 | 0 | - | - | - | - |
| pypdf_gdoc | downloaded as is | pdf | sanitised | 9.7 | 0 | alt_text 4, metadata 1 | - | 0 / 0 | 0 |
| pypdf_minimal | downloaded as is | pdf | sanitised | 7.5 | 0 | metadata 1 | - | 0 / 0 | 0 |
| qr_code | downloaded as is | png | sanitised | 9.4 | 0 | qr_codes 1, text_chunks 3 | - | 0 / 0 | 0 |
| rcpt_sroie | downloaded as is | jpeg | sanitised | 8.7 | 0 | comments 1, images_low_ocr_confidence 1 | - | 0 / 0 | 0 |
| web_compressed.tracemonkey-pldi-09 | downloaded as is | pdf | sanitised | 84.3 | 136 | covered_text 28, found_by_page_ocr 13, images_low_ocr_confidence 3, metadata 1 | - | 0 / 70 | 0 |
| web_dummy | downloaded as is | pdf | sanitised | 9.2 | 0 | bookmarks 1, metadata 1 | - | 0 / 0 | 0 |
| web_fw9 | downloaded as is | pdf | sanitised | 31.8 | 8 | metadata 1, old_versions 1, xmp_metadata 1 | - | 0 / 8 | 0 |
| wm_Mustermann_Deutscher | downloaded as is | jpeg | sanitised | 8.9 | 0 | exif 1, images_low_ocr_confidence 1, xmp 1 | - | 0 / 0 | 0 |
| wm_Norwegian_Passport_S | downloaded as is | jpeg | sanitised | 12.6 | 0 | images_low_ocr_confidence 1 | - | 0 / 0 | 0 |
| wm_ssn_sample | downloaded as is | png | sanitised | 10.3 | 0 | images_low_ocr_confidence 1, text_chunks 1 | - | 0 / 0 | 0 |
| hid_annots_meta_attach | hidden content in downloaded forms | pdf | sanitised | 26.8 | 2 | attachments 1, comments 2, covered_text 7, metadata 1, xmp_metadata 1 | 0 | 0 / 1 | 0 |
| hid_form_fields | hidden content in downloaded forms | pdf | sanitised | 42.4 | 5 | form_fields 4, metadata 1, xmp_metadata 1 | 0 | 0 / 5 | 0 |
| hid_incremental | hidden content in downloaded forms | pdf | sanitised | 9.5 | 0 | alt_text 4, metadata 1, old_versions 1 | 0 | 0 / 0 | 0 |
| hid_white_tiny | hidden content in downloaded forms | pdf | sanitised | 30.0 | 0 | hidden_text 2, metadata 1 | 0 | 0 / 0 | 0 |
| inv_chat_hinglish | invented | png | sanitised | 8.6 | 3 | image_text_values 3 | 0 | 0 / 3 | 0 |
| inv_photo_of_paper | invented | jpeg | sanitised | 12.4 | 0 | images_low_ocr_confidence 1 | 0 | 0 / 0 | 0 |
| inv_scanned_letter | invented | pdf | sanitised | 9.7 | 6 | image_text_values 6 | 0 | 0 / 5 | 0 |
| inv_specimen_card | invented | png | sanitised | 9.7 | 0 | id_card_images 1 | 0 | 0 / 0 | 0 |
| inv_table | invented | pdf | sanitised | 8.6 | 18 | - | 0 | 0 / 18 | 0 |
| inv_two_column_names | invented | pdf | sanitised | 7.8 | 5 | found_by_page_ocr 1 | 0 | 0 / 5 | 0 |
| inv2_comb_form_image | downloaded as is | png | sanitised | 11.1 | 3 | image_text_values 3 | 0 | 0 / 3 | 0 |
| inv2_comb_form_pdf | downloaded as is | pdf | sanitised | 9.3 | 3 | - | 0 | 0 / 3 | 0 |
| inv2_transparent_text | downloaded as is | png | sanitised | 11.6 | 2 | image_text_values 2 | 0 | 0 / 2 | 0 |
| pl_face_caption | downloaded + planted values | jpeg | sanitised | 12.1 | 4 | faces 1, image_text_values 4, label_rule_values 1 | 0 | 0 / 4 | 0 |
| pl_in_uidai_doclist | downloaded + planted values | pdf | sanitised | 178.6 | 75 | alt_text 285, covered_text 133, faces 1, found_by_page_ocr 34, hidden_text 4, id_card_images 17, image_text_values 3, images_low_ocr_confidence 5, links 3, metadata 1, qr_codes 1, xmp_metadata 1 | 0 | 0 / 26 | {'ADDRESS': 1} |
| pl_inv_sample | downloaded + planted values | pdf | sanitised | 12.5 | 8 | covered_text 10, id_card_images 1, image_metadata 1, metadata 1, xmp_metadata 1 | 0 | 0 / 8 | 0 |
| pl_ocr_acroform | downloaded + planted values | pdf | sanitised | 10.1 | 0 | hidden_text 1, metadata 1, xmp_metadata 1 | 0 | 0 / 0 | 0 |
| pl_ocr_c03-29 | downloaded + planted values | pdf | sanitised | 13.6 | 17 | faces 1, found_by_page_ocr 2, id_card_images 1, image_text_values 10, label_rule_values 2, metadata 1 | 0 | 0 / 14 | 0 |
| pl_ocr_francais | downloaded + planted values | pdf | sanitised | 10.6 | 7 | covered_text 1, faces 2, found_by_page_ocr 1, image_text_values 4, label_rule_values 2, metadata 1, xmp_metadata 1 | 0 | 0 / 5 | 0 |
| pl_ocr_linn | downloaded + planted values | pdf | sanitised | 25.1 | 21 | faces 1, found_by_page_ocr 5, id_card_images 1, image_text_values 11, metadata 1, xmp_metadata 1 | 0 | 0 / 16 | 0 |
| pl_ocr_multipage | downloaded + planted values | pdf | sanitised | 37.9 | 33 | bookmarks 4, covered_text 25, faces 2, found_by_page_ocr 2, hidden_text 1, id_card_images 1, image_text_values 22, images_low_ocr_confidence 2, label_rule_values 2, metadata 1, xmp_metadata 1 | 0 | 0 / 25 | 0 |
| pl_ocr_rotated_skew | downloaded + planted values | pdf | sanitised | 20.7 | 1 | faces 1, found_by_page_ocr 1, hidden_text 1, id_card_images 1, metadata 1, xmp_metadata 1 | 0 | 0 / 1 | 0 |
| pl_ocr_tagged | downloaded + planted values | pdf | sanitised | 12.0 | 10 | bookmarks 2, covered_text 2, id_card_images 1, links 2, metadata 1, xmp_metadata 1 | 0 | 0 / 10 | 0 |
| pl_receipt | downloaded + planted values | jpeg | sanitised | 11.3 | 0 | comments 1, images_low_ocr_confidence 1 | 0 | 0 / 0 | 0 |
| pl_typewriter | downloaded + planted values | png | sanitised | 16.1 | 2 | image_text_values 2 | 0 | 0 / 2 | 0 |
| pl_web_compressed.tracemonkey-pldi-09 | downloaded + planted values | pdf | sanitised | 121.1 | 150 | covered_text 36, found_by_page_ocr 20, id_card_images 1, images_low_ocr_confidence 3, metadata 1 | 0 | 0 / 83 | 0 |
| pl_web_fw9 | downloaded + planted values | pdf | sanitised | 54.6 | 16 | covered_text 16, id_card_images 1, metadata 1, xmp_metadata 1 | 0 | 0 / 16 | 0 |
