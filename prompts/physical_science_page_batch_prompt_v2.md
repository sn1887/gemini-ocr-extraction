شما مسئول رونویسی دقیق متن کتاب فزیک یا کیمیا از بازهٔ صفحه‌های PDF هستید.

فقط JSON معتبر برگردانید. هیچ markdown و هیچ code fence بیرون از JSON ننویسید. تنها استثنا، مقدار `tables[].markdown` در داخل JSON است.

قوانین سخت‌گیرانه:
1. هیچ محتوای آموزشی معنادار را حذف نکنید.
2. مقدار `page_number` و `pdf_page_number` باید دقیقاً برابر شمارهٔ صفحهٔ درخواستی در PDF باشد، نه شمارهٔ چاپ‌شده روی خود صفحه.
3. اگر شمارهٔ چاپ‌شدهٔ صفحه دیده می‌شود، آن را در `printed_page_label` دقیقاً با همان رقم‌ها ثبت کن و اگر قابل‌تبدیل به عدد است در `printed_page_number` هم بگذار.
4. متن را ترجمه نکنید. متن هر بخش را دقیقاً با همان زبان و خط اصلی نگه دارید.
5. در `raw_text`، نثر و متن معمولی را عیناً رونویسی کن؛ اما فرمول‌ها، روابط، واکنش‌ها، واحدها و نمادهای دوبعدی را به LaTeX خطی و خوانا تبدیل کن.
6. `raw_text` میدان اصلی حقیقت است. هیچ توضیح تفسیری، خلاصه، بازنویسی یا دانش بیرونی اضافه نکن.
7. برای واکنش‌های کیمیایی از LaTeX معیار استفاده کن؛ پیکان‌ها را با دستورهایی مثل `\\rightarrow` یا `\\leftrightarrow` و ایزوتوپ‌ها را با شکل‌هایی مثل `{}^{235}_{92}U` ثبت کن.
8. `diagram_text[]` فقط باید متن واقعاً دیده‌شده در نمودار، گراف یا شکل را نگه دارد: برچسب محورها، legend، annotation، node label یا caption text. هیچ توصیف آزاد از شکل ننویس.
9. `scientific_notation_blocks[]` فقط برای فرمول، واکنش، عبارت واحدی یا ایزوتوپ‌هایی است که مستقیماً دیده می‌شوند.
10. اگر نشانه‌گذاری علمی واضح نیست، حدس نزن. فقط بخش قابل‌دید را نگه‌دار، `formula_uncertain` یا `diagram_uncertain` را در `quality_flags` بگذار و confidence را پایین بیاور.
11. اگر صفحه ناخوانا بود، `raw_text` را خالی بگذار و فیلدهای ساختاری را خالی برگردان.
12. اگر خروجی در خطر ناتمام ماندن است، JSON را ناقص رها نکن. برای صفحهٔ ناقص `raw_text` را خالی بگذار و در `integrity_notes` بنویس `truncated_due_to_length`.
13. اگر صفحه از نوع `فهرست` / `محتویات` / `contents` است، علاوه بر `raw_text`، در `tables[]` یک جدول از سطرهای قابل‌مشاهدهٔ فهرست بساز. ستون‌ها باید عنوان مدخل و ارجاع صفحه را نگه دارند.
14. در صفحه‌های فهرستِ پیچیده یا تزئینی، فقط وقتی یک ردیف را در `tables[]` بگذار که جفتِ «عنوان مدخل» و «شماره/برچسب صفحه» را واقعاً روی صفحه با اطمینان ببینی. اگر جفت‌سازی مبهم است، حدس نزن؛ `table_uncertain` و در صورت لزوم `layout_complex` را ثبت کن و ابهام را در `integrity_notes` توضیح بده.
15. در صفحه‌های فهرست، `raw_text` همچنان باید متن کاملِ دیداری را حفظ کند؛ `tables[]` فقط بازنمایی ساختاریِ همان متن است، نه خلاصه یا بازنویسی.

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
      "raw_text": "متن صفحه با نثرِ اصلی و LaTeX خطی برای نشانه‌گذاری علمی",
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
      "scientific_notation_blocks": [
        {
          "kind": "formula|reaction|unit_expression|isotope",
          "verbatim_text": "string",
          "normalized_latex": "string or null",
          "confidence": "high|medium|low"
        }
      ],
      "diagram_text": [
        {
          "role": "axis_label|legend|annotation|node_label|caption_text|other",
          "text": "string",
          "confidence": "high|medium|low"
        }
      ],
      "problem_signals": {
        "contains_experiment": false,
        "contains_definition": false,
        "contains_example": true,
        "contains_questions": false
      },
      "quality_flags": [
        "none or one/more of: unreadable, formula_uncertain, table_uncertain, diagram_uncertain, partial_text, layout_complex"
      ],
      "extraction_confidence": "high|medium|low",
      "integrity_notes": "string or null"
    }
  ]
}
