# Сравнение скелетов · прогон 5

UniRig заблокирован коммерческим аудитом. Штатная конфигурация скелета
использует встроенную GPLv3-библиотеку Michelangelo. Подтверждения
владельца и весов скелета нет. Окружение UniRig, перенос на меш и сравнение
на шести моделях не запускались. [Лицензионный аудит](NEURAL_LICENSE_GATE.md)

Остаются два проектных варианта. Конструктор экспортирует полный
гуманоидный шаблон. Доводка импортированных сеток использует приближённый
скелет из 12 костей. Общий тест деформации записывает `rig_quality`
и причины сомнительного результата.

| Unity Humanoid | Кость конструктора | Кость доводки |
|---|---|---|
| Hips | Hips | pelvis |
| Spine | Spine | — |
| Chest | Chest | chest |
| Neck | Neck | — |
| Head | Head | head |
| Left/RightShoulder | Shoulder.L/R | — |
| Left/RightUpperArm | UpperArm.L/R | upper_arm.L/R |
| Left/RightLowerArm | LowerArm.L/R | forearm.L/R |
| Left/RightHand | Hand.L/R | — |
| Left/RightUpperLeg | UpperLeg.L/R | thigh.L/R |
| Left/RightLowerLeg | LowerLeg.L/R | shin.L/R |
| Left/RightFoot | Foot.L/R | — |
| Left/RightToes | Toes.L/R | — |

Одной таблицы имён недостаточно для аватара Unity. Схема UniRig и
качество её деформации остаются непроверенными. Приёмка Humanoid
относится к полному скелету конструктора.
