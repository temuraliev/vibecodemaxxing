# UI UX Pro Max 2.15.0

Исходник — [выпуск Next Level Builder](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/releases/tag/v2.15.0), [ревизия a38d04c3d5c298c851dbe5e6ee1965ee3de42cb5](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/tree/a38d04c3d5c298c851dbe5e6ee1965ee3de42cb5/src/ui-ux-pro-max). Условия распространения находятся в [LICENSE](LICENSE).

Из `src/ui-ux-pro-max/` взяты оригинальный модуль поиска `scripts/core.py` и таблицы `data/*.csv`, перечисленные в [SHA256SUMS](SHA256SUMS). Файлы сохранены без изменений. Поиск из [tools/design.py](../../tools/design.py) использует только эти таблицы. В поставку не входят сторонний скил с собственной маршрутизацией, установка пакетов, генератор файлов проекта и обновление каталогов по сети.

Проверка из этой папки в Linux — `sha256sum -c SHA256SUMS`. При обновлении сверь новую ревизию, лицензию, импорты и операции ввода-вывода. Проверь состав полей в адаптере и результаты запросов. Обнови контрольные суммы только после сверки с источником.
