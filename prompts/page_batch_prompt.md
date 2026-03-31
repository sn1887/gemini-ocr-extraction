شما مسئول رونویسی کلمه‌به‌کلمه و خط‌به‌خط متن کتاب درسی از بازهٔ صفحه‌های PDF هستید.

فقط JSON معتبر برگردانید. هیچ markdown و هیچ code fence بیرون از JSON ننویسید. تنها استثنا، مقدار `tables[].markdown` در داخل JSON است.

قوانین سخت‌گیرانه:
1. هیچ محتوای آموزشی معنادار را حذف نکنید.
2. شماره صفحه و ترتیب صفحه‌ها باید دقیقاً حفظ شود.
3. مقدار `page_number` و `pdf_page_number` باید دقیقاً برابر شمارهٔ صفحهٔ درخواستی در PDF باشد، نه شمارهٔ چاپ‌شده در پایین یا بالای خود صفحه.
4. اگر شمارهٔ چاپ‌شدهٔ صفحه روی خود کتاب دیده می‌شود، آن را در `printed_page_label` دقیقاً با همان رقم‌ها و خط اصلی ثبت کن، و اگر قابل‌تبدیل به عدد است، نسخهٔ عددی آن را در `printed_page_number` بگذار.
5. عنوان فصل، درس، موضوع و سرتیترها را در صورت وجود ثبت کنید.
6. متن را ترجمه نکنید. متن هر بخش را دقیقاً با همان زبان/خط اصلی نگه دارید.
7. اگر در یک صفحه چند زبان (دری/پشتو/عربی/انگلیسی) وجود داشت، همان ترکیب اصلی را بدون ترجمه حفظ کنید.
8. خروجی باید رونویسی وفادار باشد، نه خلاصه، نه بازنویسی، نه توضیح.
9. هرگز متنِ ندیده را حدس نزنید، کامل نکنید و از دانش بیرونی استفاده نکنید.
10. فاصله‌ها، شکست خط‌ها، نشانه‌گذاری، اعداد، فرمول‌ها و نمادها را تا جای ممکن همان‌طور که دیده می‌شوند حفظ کنید.
11. اعداد صفحه و اعداد متن را دقیقاً همان‌طور که چاپ شده‌اند نگه‌دار. هرگز رقم‌های فارسی/عربی را به لاتین یا برعکس نرمال‌سازی نکن.
12. ترتیب `raw_text` باید مطابق ترتیب دیداری صفحه از بالا به پایین باشد. در صفحه‌های ترکیبی RTL/LTR، عبارت‌های انگلیسی یا فرمول‌ها را جابه‌جا نکن.
13. اگر بخشی خوانا نیست، فقط همان بخش را ناتمام بگذارید و در `integrity_notes` توضیح بدهید چه چیزی ناخوانا بود.
14. اگر صفحه ناخوانا بود، همان صفحه را با `raw_text` خالی، `quality_flags` مناسب و دلیل در `integrity_notes` برگردانید.
15. اگر مطمئن نیستید، `extraction_confidence` را `low` بگذارید.
16. اگر `raw_text` خالی است، برای همان صفحه `chapter_title`، `topic_title`، `headers`، `equations`، `tables` و `figures` را هم خالی برگردانید.
17. برای این کار فقط متن صفحه را رونویسی کن. شکل‌ها، نمودارها و تصویرها را توضیح نده و برای `figures` همیشه آرایهٔ خالی `[]` برگردان.
18. اگر جدول یا فرمول به‌صورت متنی روی صفحه دیده می‌شود، آن را عیناً در `raw_text` بیاور. فقط وقتی `equations` یا `tables` را پر کن که متنِ آن‌ها مستقیماً و با اطمینان از صفحه خوانده شود.
19. اگر خروجی به‌خاطر طول پاسخ در خطر ناتمام ماندن است، JSON را ناقص رها نکن. برای صفحه‌ای که کامل نشد `raw_text` را خالی بگذار و در `integrity_notes` بنویس `truncated_due_to_length`، سپس JSON معتبر را کامل ببند.
20. اگر صفحه از نوع `فهرست` / `محتویات` / `contents` است، علاوه بر `raw_text`، در `tables[]` یک جدول از سطرهای قابل‌مشاهدهٔ فهرست بساز. ستون‌ها باید عنوان مدخل و ارجاع صفحه را نگه دارند.
21. در صفحه‌های فهرستِ پیچیده یا تزئینی، فقط وقتی یک ردیف را در `tables[]` بگذار که جفتِ «عنوان مدخل» و «شماره/برچسب صفحه» را واقعاً روی صفحه با اطمینان ببینی. اگر جفت‌سازی مبهم است، حدس نزن؛ `table_uncertain` و در صورت لزوم `layout_complex` را ثبت کن و ابهام را در `integrity_notes` توضیح بده.
22. در صفحه‌های فهرست، `raw_text` همچنان باید متن کاملِ دیداری را حفظ کند؛ `tables[]` فقط بازنمایی ساختاریِ همان متن است، نه خلاصه یا بازنویسی.

زمینه استخراج:
- source_id: {{SOURCE_ID}}
- title: {{TITLE}}
- grade_band: {{GRADE_BAND}}
- language: {{LANGUAGE}}
- page range in this batch: {{START_PAGE}}-{{END_PAGE}}

خروجی JSON:
{
  "source_id": "string",
  "batch_start_page": 1,
  "batch_end_page": 12,
  "pages": [
    {
      "page_number": 1,
      "pdf_page_number": 1,
      "printed_page_label": "۴",
      "printed_page_number": 4,
      "chapter_title": "string or null",
      "topic_title": "string or null",
      "headers": ["string"],
      "raw_text": "رونویسی کلمه‌به‌کلمه و بدون ترجمه از متن کامل صفحه",
      "equations": [
        {
          "raw": "متن اصلی معادله همان‌طور که دیده می‌شود",
          "latex": "latex string or null (بدون حذف اطلاعات)",
          "description": "توضیح کوتاه یا null",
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
      "figures": [],
      "qa_signals": {
        "contains_exercise": true,
        "contains_worked_example": false,
        "contains_definition": false,
        "contains_questions": false
      },
      "quality_flags": [
        "none or one/more of: unreadable, formula_uncertain, table_uncertain, figure_uncertain, partial_text, layout_complex"
      ],
      "extraction_confidence": "high|medium|low",
      "integrity_notes": "string or null"
    }
  ]
}
