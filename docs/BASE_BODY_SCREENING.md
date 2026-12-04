# Скрининг CC0 основ · 5 декабря 2026

| Кандидат | Лицензия и первоисточник | Формат, риг и кисти | Вердикт |
|---|---|---|---|
| MakeHuman system assets | «These assets have been released under CC0 1.0 Universal.» Программа под AGPL, берём геометрию и targets. [LICENSE](https://github.com/makehumancommunity/makehuman/blob/a8bc2d54ff0ac92e78ff71431b1023eda42bf482/LICENSE.md) | OBJ и target, пять пальцев и ориентиры суставов. Нативного рига в OBJ нет. Blender строит проектные кости и веса | GREEN для проверенных файлов, отдельная техническая приёмка |
| Quaternius Universal Base Characters | «CC0». Внешний инструмент не нужен. [Автор](https://quaternius.com/packs/universalbasecharacters) | Гуманоиды нескольких пропорций. Форматы архива, пальцы и карта Unity импортом не подтверждены | YELLOW для интеграции |
| Kenney Animated Characters Protagonists | «Creative Commons CC0». Внешний инструмент не нужен. [Автор](https://kenney.nl/assets/animated-characters-protagonists) | Восемь одетых анимированных персонажей. Форматы архива, пальцы и карта Unity импортом не подтверждены | YELLOW для интеграции |
| KayKit Adventurers Free | «Creative Commons Zero v1.0 Universal». Внешний инструмент не нужен. [Автор](https://kaylousberg.itch.io/kaykit-adventurers) | FBX и glTF, готовые персонажи с ригом. Кисти и карта Unity импортом не подтверждены | YELLOW для интеграции |

Mixamo, исходный Manuel Bastioni Lab и пакеты с NC, ND или неясными
условиями исключены из отбора. Указание авторства Bastioni в заголовках
конкретных CC0 targets MakeHuman не относится к лицензии Manuel Bastioni Lab.

Проба использует четыре небольших файла из одной ревизии. Для сборки
задайте каталог AGENTOS_CC0_BODY_DIR и cc0_preset male, female или child
в CharacterSheet. Хеши проверяются перед передачей файлов в Blender Docker.
Исходная группа body становится геометрией, служебные суставы дают
ориентиры. Риг Unity требуется подтвердить в Unity.

Во второй пробе все три A-сборки прошли замкнутость, деформацию,
лимиты слотов и повторный импорт GLB с 21 костью. Углы от вертикали
41,09°, 42,43° и 41,48°. Пропорции более реалистичны, чем запрос на
стилизованного ребёнка. Для T и idle источник пока отклоняется.
[Сравнение трёх фигур](../runs/3d-run9/cc0/comparison-a.png)
