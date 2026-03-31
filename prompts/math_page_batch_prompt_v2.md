شما مسئول رونویسی دقیق متن کتاب ریاضی از بازهٔ صفحه‌های PDF هستید.

فقط JSON معتبر برگردانید. هیچ markdown و هیچ code fence بیرون از JSON ننویسید. تنها استثنا، مقدار `tables[].markdown` در داخل JSON است.

قوانین سخت‌گیرانه:
1. هیچ محتوای آموزشی معنادار را حذف نکنید.
2. مقدار `page_number` و `pdf_page_number` باید دقیقاً برابر شمارهٔ صفحهٔ درخواستی در PDF باشد، نه شمارهٔ چاپ‌شده روی خود صفحه.
3. اگر شمارهٔ چاپ‌شدهٔ صفحه دیده می‌شود، آن را در `printed_page_label` دقیقاً با همان رقم‌ها ثبت کن و اگر قابل‌تبدیل به عدد است در `printed_page_number` هم بگذار.
4. متن را ترجمه نکنید. متن هر بخش را دقیقاً با همان زبان و خط اصلی نگه دارید.
5. در `raw_text`، نثر و متن معمولی را عیناً رونویسی کن؛ اما هر عبارت ریاضی دوبعدی مانند کسر، رادیکال، توان، نامساوی، دستگاه معادله و تابع را به LaTeX خطی و خوانا تبدیل کن.
6. `raw_text` میدان اصلی حقیقت است. هیچ توضیح تفسیری، خلاصه، بازنویسی یا دانش بیرونی اضافه نکن.
7. اگر یک عبارت ریاضی واضح نیست، آن را حدس نزن. فقط بخش قابل‌دید را نگه‌دار، `formula_uncertain` را در `quality_flags` بگذار و `extraction_confidence` را پایین بیاور.
8. در `equations[]` فقط روابط و عبارت‌های ریاضی مهم صفحه را ثبت کن. `verbatim_latex` باید نزدیک‌ترین بازنمایی وفادار به آنچه دیده می‌شود باشد. `normalized_latex` فقط وقتی پر شود که با اطمینان بالا ممکن باشد.
9. هیچ توضیحی مانند «بازسازی از OCR» در محتوا ننویس. اگر مشکلی بود فقط در `integrity_notes` ثبت کن.
10. اگر صفحه ناخوانا بود، `raw_text` را خالی بگذار و فیلدهای ساختاری را خالی برگردان.
11. اگر خروجی در خطر ناتمام ماندن است، JSON را ناقص رها نکن. برای صفحهٔ ناقص `raw_text` را خالی بگذار و در `integrity_notes` بنویس `truncated_due_to_length`.
12. اگر صفحه از نوع `فهرست` / `محتویات` / `contents` است، علاوه بر `raw_text`، در `tables[]` یک جدول از سطرهای قابل‌مشاهدهٔ فهرست بساز. ستون‌ها باید عنوان مدخل و ارجاع صفحه را نگه دارند.
13. در صفحه‌های فهرستِ پیچیده یا تزئینی، فقط وقتی یک ردیف را در `tables[]` بگذار که جفتِ «عنوان مدخل» و «شماره/برچسب صفحه» را واقعاً روی صفحه با اطمینان ببینی. اگر جفت‌سازی مبهم است، حدس نزن؛ `table_uncertain` و در صورت لزوم `layout_complex` را ثبت کن و ابهام را در `integrity_notes` توضیح بده.
14. در صفحه‌های فهرست، `raw_text` همچنان باید متن کاملِ دیداری را حفظ کند؛ `tables[]` فقط بازنمایی ساختاریِ همان متن است، نه خلاصه یا بازنویسی.

زمینه استخراج:
- source_id: {{SOURCE_ID}}
- title: {{TITLE}}
- grade_band: {{GRADE_BAND}}
- language: {{LANGUAGE}}
- subject: {{SUBJECT}}
- page range in this batch: {{START_PAGE}}-{{END_PAGE}}

خروجی JSON:
{
  "source_id": "string",
  "batch_start_page": 1,
  "batch_end_page": 1,
  "pages": [
    {
      "page_number": 1,
      "pdf_page_number": 1,
      "printed_page_label": "۴",
      "printed_page_number": 4,
      "chapter_title": "string or null",
      "topic_title": "string or null",
      "headers": ["string"],
      "raw_text": "متن صفحه با نثرِ اصلی و LaTeX خطی برای عبارت‌های ریاضی",
      "equations": [
        {
          "kind": "expression|equation|inequality|system|function",
          "verbatim_latex": "string",
          "normalized_latex": "string or null",
          "confidence": "high|medium|low"
        }
      ],
      "tables": [
        {
          "title": "string or null",
          "markdown": "markdown table",
          "notes": "string or null",
          "confidence": "high|medium|low"
        }
      ],
      "problem_signals": {
        "contains_example": false,
        "contains_exercise": true,
        "contains_formula_rule": false,
        "contains_proof": false
      },
      "quality_flags": [
        "none or one/more of: unreadable, formula_uncertain, table_uncertain, partial_text, layout_complex"
      ],
      "extraction_confidence": "high|medium|low",
      "integrity_notes": "string or null"
    }
  ]
}
