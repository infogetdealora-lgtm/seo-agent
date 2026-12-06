# Migrations — التغيير في الداتابيز معاه rollback مكتوب

القاعدة (البند 84): أي تغيير في قاعدة البيانات بييجي معاه **migration** و**rollback مكتوب**، والاتنين في نفس الكوميت.

## الإعداد
- `alembic.ini` في جذر المشروع، و`migrations/` فيه `env.py` و`versions/`.
- `env.py` بياخد الـURL من إعدادات التطبيق نفسها (`get_settings().database_url`)، فالـmigration مستحيل تتوجه لداتابيز غير اللي التطبيق شغال عليها.
- `0001_baseline` هو نقطة البداية: الجداول كانت بتتعمل من `Base.metadata` عند التشغيل، فالـbaseline بيسجل الوضع الحالي ومش بيغير حاجة.

## تغيير جديد — الخطوات
1. عدّل الموديل في `app/db/models.py`.
2. `alembic revision -m "add keyword_ideas"`.
3. اكتب `upgrade()` و**اكتب `downgrade()` فورًا** — مش بعدين.
4. جرّب الاتنين على داتابيز فاضية: `alembic upgrade head` ثم `alembic downgrade -1`، والاتنين من غير خطأ.
5. في نفس الكوميت: اختبار في `tests/` بيتحقق من الحساب/السلوك اللي التغيير ده بيدعمه.

## الرجوع في الإنتاج
1. `alembic downgrade -1` (بيرجع آخر تغيير واحد).
2. رجّع الكود لنفس النقطة: Render → Deploys → rollback للـdeploy السابق.
3. الاتنين مع بعض — مفيش رجوع لكود قديم على سكيما جديدة.

## اللي بيتحقق آليًا
`tests/test_migrations.py`: الـenv بيفتح، فيه head واحد بس، وكل revision فيه `upgrade` و`downgrade`، وأي تغيير حقيقي (مش الـbaseline) لازم `downgrade` بتاعه فيه كود مش `pass`.
