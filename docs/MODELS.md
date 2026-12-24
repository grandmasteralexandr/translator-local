# Модели для booktr: что проверено и что изучено

Журнал моделей, версий llama.cpp и параметров сервера. Заметки на 11.12.2026.
Эталонные переводы для сравнения моделей лежат локально в `books/baseline-qwen3.6-2026-12-11/`
(в git не попадают): там же их README с результатами и списком известных ошибок.

Обозначения: **проверено** — переводили этой моделью и мерили; **изучено** — только читали карточку
модели и метаданные файла, на переводе не запускали.

---

## Проверено

### Qwen3.6-35B-A3B-uncensored-heretic Q4_K_M — ранняя версия (основная модель на 11.12.2026)

| | |
|---|---|
| Файл | `Qwen3.6-35B-A3B-uncensored-heretic-Q4_K_M.gguf`, 21 166 757 760 байт |
| sha256 | `95406a828b6b333dd6d7cb073a1751721f887a3e1d813e275eb21ea02a05de6d` |
| Автор | llmfan46 (Heretic v1.2.0, KL 0.0015, отказы 10/100 против 83/100 у оригинала) |
| Откуда | ранняя версия `llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-GGUF` (скачана 07.05.2026; автор перезалил файлы 29.05.2026 и стёр историю). Точная копия по sha256: [TopherAU/Qwen3.6-35B-A3B-uncensored-heretic-GGUF](https://huggingface.co/TopherAU/Qwen3.6-35B-A3B-uncensored-heretic-GGUF) |
| Архитектура | `qwen35moe`: 40 слоёв, из них 10 с обычным вниманием (2 KV-головы × 256), 30 линейных (Gated DeltaNet); 256 экспертов, 8 активных; родной контекст 262144 |

**Скорость** (рассказ «Тяжёлый день», 48 абзацев, ru→en, пакеты по ~2950 токенов):

| Конфигурация | Генерация | Время |
|---|---|---|
| llama.cpp b9049, `--threads 12` | 38–40 т/с | 1 мин 49 с |
| llama.cpp b9049, `--threads 6` | 49–50 т/с | 1 мин 34 с |
| llama.cpp `cbd1574`, `--threads 6` | **56 т/с** | **1 мин 23 с** |
| то же без `--load-mode none` (mmap) | 56 т/с (2-й прогон), 54 т/с (1-й) | 1 мин 22 с |

Длинный контекст (кодинг, `-c 262144`, кэш `q4_0`): запрос на 119 тыс. токенов читается за ~4 мин (526 т/с),
ответ — 28 т/с; деталь из середины кода найдена верно. Видеопамять 11,9 из 12,3 ГБ.

**Качество** («Искры надежды», ru→en, 139 абзацев): `booktr check` — без проблем; ошибки оформления
диалогов см. README эталона. Известные смысловые ошибки:
«Я совершенно не против» → *I am quite against it*; «полуроты» → *half a platoon*;
«Землянка» → *Zemlyanka*, если не поправить словарь. Редактор (`--edit-pass`) их не исправляет.
Отказов переводить не было (в том числе в боевых сценах «Courageous»).

---

## Изучено, но не запускали

### Qwen3.6 heretic Q4_K_M — обновлённая версия llmfan46 (с 29.05.2026)

`llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-GGUF`, 21 233 608 512 байт. По сравнению с нашей
(сверены заголовки обоих файлов):
- в 30 линейных слоях `ssm_alpha`, `ssm_beta`: Q4_K → **Q8_0**; `ssm_out`: Q4_K → **Q6_K**
  (эти тензоры плохо переносят 4 бита; +67 МБ, на скорость почти не влияет);
- новый шаблон чата: `preserve_thinking` (по умолчанию включён), `<|think_on|>`/`<|think_off|>`,
  роль `developer`. На booktr не влияет (`enable_thinking=false` работает так же).

### Qwen3.6 heretic Native-MTP-Preserved — текущая модель (с 24.12.2026)

`llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-GGUF`, Q4_K_M 21 780 313 248 байт
(sha256 на Hugging Face `fc89d923…`; у нас не сверяли). Та же модель (Heretic v1.3.0, KL 0.0015, отказы 10/100),
уточнённое квантование `ssm`, плюс сохранены MTP-слои (`--spec-type draft-mtp`).

Проверено 24.12.2026, без MTP, те же параметры сервера (`--n-cpu-moe 22`, 16k, q8_0):
- скорость: «Тяжёлый день» **58 т/с, 1 мин 19 с** (старая версия 56 т/с, 1 мин 22 с); «Искры» 55 т/с, «Courageous» 57 т/с;
- «Искры надежды» (`books/compare/qwen3.6-mtp/`): `check` чистый; #51 «не против» теперь верно
  (*I’m quite okay with that*), #76 «полуроты» — по-прежнему *half a platoon*; диалоги на уровне старой
  версии (13 ошибок «точка перед said» против 11 и 15);
- «Courageous», 293 абзаца: 0 абзацев со словами другого языка, 0 предупреждений.
С MTP (`--spec-type draft-mtp`, `--n-cpu-moe 24`, видеопамять 10,6 ГБ): «Тяжёлый день» **65 т/с, 1 мин 11 с**
(+12%). С `--n-cpu-moe 22` тоже запускается (видеопамять 11,6 из 12 ГБ), это рабочее значение;
скорость на 22 не мерили.

Кодинг, 256k контекста, кэш q4_0, MTP, `--n-cpu-moe 27` (видеопамять 11,8 ГБ), 24.12.2026:

| Запрос | Чтение промпта | Ответ | Принято черновиков MTP |
|---|---|---|---|
| короткий (написать класс на Python) | — | **84 т/с** | 87% |
| 109k токенов кода llama.cpp | 490 т/с (~3,7 мин) | **44 т/с** (без MTP на 119k было 28 т/с) | 59% |

Чтение длинного промпта немного медленнее, чем без MTP (526 т/с): на процессоре на 3 слоя экспертов больше.

Кодинг, 128k контекста, кэш q8_0, MTP, `--n-cpu-moe 25` (видеопамять 11,9 ГБ), 24.12.2026 — **основной вариант для кодинга**
(кэш q8_0 почти без потерь, по скорости не хуже 256k/q4_0):

| Запрос | Чтение промпта | Ответ | Принято черновиков MTP |
|---|---|---|---|
| короткий (написать класс на Python) | — | **80 т/с** | 79% |
| 109k токенов кода llama.cpp | 512 т/с (~3,5 мин) | **44 т/с** | 59% |

Картинки (mmproj `Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-mmproj-BF16.gguf`, 0,9 ГБ, из того же репозитория),
128k, `--n-cpu-moe 28`, без MTP, видеопамять 10,7 ГБ, 24.12.2026: синтетическая картинка (3 цветные фигуры, строки на русском,
английском и код) — всё распознано дословно; фото заснеженной горы описано верно (мелкая выдумка: «деревья»).
Картинка 1024 px ≈ 670 токенов, обработка 3–4 с, ответ 55 т/с. С MTP (`--spec-type draft-mtp`, тот же `--n-cpu-moe 28`, видеопамять 11,6 ГБ)
картинки работают так же правильно, ответ 63–79 т/с (на тексте 71 т/с).

### Другие «uncensored» Qwen3.6-35B-A3B (по популярности на 11.12.2026)

| Модель | Скачиваний | Отказы | KL | Заметки |
|---|---|---|---|---|
| [HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive](https://huggingface.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive) | 1,46 млн, 4,2 тыс. ♥ | 0/465 | не опубликован | «Aggressive» = сильнее вмешательство; свои кванты K_P (Q4_K_P 23,4 ГБ, Q4_K_M 21,2 ГБ); файлы не обновлялись с 17.04.2026 (старый рецепт `ssm`). Запасной вариант, если начнутся отказы |
| [huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated-MTP-GGUF](https://huggingface.co/huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated-MTP-GGUF) | 668 тыс. | не указано | не указано | классическая abliteration, с MTP |
| [Bahushruth/Qwen3.6-35B-A3B-abliterated-v4](https://huggingface.co/Bahushruth/Qwen3.6-35B-A3B-abliterated-v4) | 175 тыс. | 0/16 | не указано | norm-preserving abliteration |

Для перевода важнее малое отклонение от оригинала (KL), чем «0 отказов»: отказ booktr заметит
(абзац останется непереведённым, будет предупреждение), а тихую порчу качества — нет.

### Qwen4-35B-A3B (вышла 3–4.12.2026)

- 35B, 3B активных + таблица n-грамм на 20B (PLE) + MTP на 2B; 40 слоёв, та же схема 3:1
  (Gated DeltaNet / Qwen Sparse Attention); 256 экспертов, 8 + 1 общий; родной контекст 1 048 576.
- Q4 весит 33–38 ГБ, из них ~11,5 ГБ — таблица n-грамм (отдельный файл, подключается `--ple`);
  на каждый токен из неё читается одна строка, поэтому на скорость она влиять не должна (не проверено).
- llama.cpp `cbd1574` уже знает архитектуру `qwen4exp`, `--ple` и `--spec-type draft-mtp`.
- Рекомендованные параметры без рассуждений: temperature 0.7, top_p 0.8, top_k 20, presence_penalty 1.5
  (для перевода presence_penalty лучше 0: в карточке предупреждают о смешении языков).
- Кандидаты: `unsloth/Qwen4-35B-A3B-GGUF` UD-Q4_K_M (35,2 ГБ, самый популярный);
  `ggml-org/Qwen4-35B-A3B-GGUF` Q4_K_M (32,9 ГБ, официальная конвертация без imatrix).
  Версии без цензуры совсем свежие — подождать 1–2 недели.
- Нужно ~35 ГБ на диске.

#### Qwen4 без цензуры: выбор (изучено 11.12.2026, не запускали)

Сравнивали по опубликованным замерам: насколько модель отличается от оригинала (KL, MMLU) и сколько отказов.

| Модель | Скачиваний | Q4 | Отказы | Отличие от оригинала | Вердикт |
|---|---|---|---|---|---|
| **[OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF](https://huggingface.co/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF)** | 0,5 млн | UD-Q4_K_XL: 24,72 + 11,52 ГБ (n-граммы) = 36,2 ГБ | 2/208 (было 206/208) | KL к оригинальному UD-Q4_K_XL 0,046 / 0,058 (JA / EN); MMLU (все 14 042 вопроса) 81,51% против 81,58% | **выбор №1** |
| [OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF](https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF) | 5,5 млн | Q4_K_M 36,0 ГБ (+ MTP 1,29 ГБ отдельно) | 1–2/100 (было 97–99/100) | MMLU (300 вопросов) 70,0% у Q4_K_M против 71,3% у BF16 той же модели; `ssm_*` оставлены в BF16 | запасной |
| [AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF](https://huggingface.co/AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF) | 7,2 млн | AD-Q4_K_M 38,58 ГБ (2 файла) | 1/20 | KL к BF16 оригинала 0,105, совпадение топ-1 88,8% | больше по размеру, мало отказов в тесте (n=20) |
| [synthetic0x/Qwen4-35B-A3B-Heretic-GGUF](https://huggingface.co/synthetic0x/Qwen4-35B-A3B-Heretic-GGUF) | 3,1 млн | Q4_K_M 36 ГБ | 0/288 (V2) | автор пишет «не без потерь»: GPQA −4 п.п., **просела связность на русском** | не брать (нам важен русский) |
| [nokeepai/Qwen4-35B-A3B-Unbound-GGUF](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF) | 0,6 млн | Q4_K_M 23,2 + 14,1 ГБ | 0,2% | MMLU 77,67% — заметно ниже оригинала (81,58%) | не брать |
| [dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF](https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF) | 1,0 млн | Q4_K_M 37,4 ГБ | — | метод не описан; лицензия не Apache | не брать |

Почему Heretic-v3 от OS-Software:
- самое подробное и крупное измерение порчи: полный MMLU почти не изменился (−0,07 п.п.), KL к оригиналу
  того же квантования ~0,05;
- **основные эксперты (routed experts) не тронуты** — бит в бит как у оригинала; правка только в выходных
  проекциях внимания слоёв 18–39 и общего эксперта 27–39;
- уже включает официальное обновление MTP от 07.12.2026 (MTP-слои тоже не тронуты) — можно ускорять
  `--spec-type draft-mtp`;
- квантование Unsloth Dynamic (UD-Q4_K_XL), то есть основа — самый проверенный вариант Qwen4.

Оговорки: файлы очень свежие (v3 выложена 11.12.2026); автор мерил на английском и японском, русский
не проверялся. Требуется llama.cpp с PR #33626 или новее (сборка `cbd1574` знает `qwen4exp` и `--ple`).
Запуск — с первым файлом `-00001-of-00002.gguf`, второй (таблица n-грамм) подхватывается сам; оба файла
должны лежать в одной папке. Ссылки — в разделе «Ссылки: карточки и скачивание».

#### Проверено 12.12.2026: Heretic-v3 UD-Q4_K_XL

sha256 обеих частей совпал с Hugging Face. llama.cpp `cbd1574`, контекст 16384, кэш `q8_0`.

| Параметр | Без MTP | С MTP (`--spec-type draft-mtp`) |
|---|---|---|
| `--n-cpu-moe` | 26 (11,4 ГБ видеопамяти) | 28 (11,0 ГБ); на 26 MTP-контекст не влезает |
| Скорость, «Тяжёлый день» (2-й прогон) | 42 т/с, 1 мин 56 с | **52 т/с, 1 мин 38 с** (принято 65% черновых токенов) |
| «Искры надежды», 139 абзацев | — | 50 т/с, 4 мин 02 с |

Для сравнения Qwen3.6: 56 т/с, 1 мин 23 с. Таблицу n-грамм держали на CPU: `-ot "per_layer_token_embd=CPU"`.

**ru→en («Искры надежды»): лучше Qwen3.6.** `check` чистый, отказов нет. Обе известные смысловые ошибки
исправлены: #51 «не против» → *Not in the least opposed* (у Qwen3.6 — *opposed*), #76 «полуроты» →
*a half-company*. Стиль живее: *weighed some twenty kilos more — and not a kilo of it muscle*,
*brought up the rear of the column*. Оформление диалогов на уровне Qwen3.6 (14 ошибок «точка перед said»).

**en→ru («Courageous», первые 293 абзаца): есть серьёзная проблема — смешение языков.** Посреди русского
текста появляются английские и даже португальские слова: «Чего вы надеетесь**learn** от экипажа…»,
«**surely**», «**talvez**», «**receber**», один абзац наполовину по-английски. Абзацев с такими вставками:

| | Абзацев из 293 |
|---|---|
| Qwen3.6 | 2 |
| Qwen4 Heretic-v3, с MTP | 13 |
| Qwen4 Heretic-v3, без MTP | 16 |
| Qwen4, только эти абзацы заново: temperature 0,6 / 0,2 | 13 из 34 / 11 из 34 |

| Qwen4 Heretic-v3, с MTP + повтор абзаца при смешении (booktr после 12.12.2026) | **2** (время +9%) |

Значит, дело не в MTP и не в температуре.

Промпт (17 «проблемных» абзацев × 3, без повторов, два прогона): как сейчас — 19 и 16 из 51;
правило «пиши всё по-русски, не оставляй английских слов» в системном промпте — 12 и 15;
то же правило по-русски — 14; правило + напоминание в конце запроса — 22 (хуже). Выигрыш в пределах разброса,
а смена промпта обнулила бы кэш всех переводов на русский — промпт не меняли. Вставки бывают не только
английские, но и португальские, индонезийские (`jauh`), польские — похоже на порчу модели, а не на непонимание задачи.
Сэмплинг не помогает: min_p 0 / 0,05 / 0,1 — 16 / 19 / 18 из 51, temperature 0,2 — почти как 0,6. То есть
чужое слово — самый вероятный вариант для модели, а не случайный выбор. Пользователь видит то же в обычном
чате на русском.

**Оригинальная Qwen4 (unsloth UD-Q4_K_XL, проверено 12.12.2026) смешивает языки так же:** 15 из 51
на тех же абзацах (Heretic-v3: 16–19), на «Courageous» после повторов booktr — те же 2 абзаца из 293,
время 5 мин 54 с. Значит, правка «без цензуры» ни при чём: так ведёт себя сама Qwen4 на русском
(или её ещё сырая поддержка в llama.cpp). Таблица n-грамм у unsloth и Heretic-v3 — один и тот же файл
(sha256 второй части совпадает), MTP встроен в основной файл у обоих. Перепроверить после обновления
llama.cpp и файлов; до тех пор для русского — Qwen3.6. Возможные причины: правка «без цензуры» (автор не проверял
русский), ещё сырая поддержка Qwen4 в llama.cpp или сама модель. Чтобы разделить, нужно сравнить
с оригинальной Qwen4 (unsloth UD-Q4_K_XL — та же основа). Теперь booktr сам ловит такие вставки
(`config.foreign_words`) и переводит абзац заново с подсказкой — остаётся столько же, сколько у Qwen3.6;
`check` показывает их как «слова другого языка». Результат лежит в `books/compare/qwen4-heretic-v3/`.
В остальном русский текст у Qwen4 естественнее: «интеллектуальным послевкусием», «книжку проглотил».

**Вывод на 12.12.2026:** ru→en — Qwen4 Heretic-v3 лучше. en→ru — с повтором при смешении языков Qwen4
пригодна, текст живее, но медленнее Qwen3.6 (с повторами ~5 абзацев из 100) примерно на 20%; стоит сравнить
на полной главе (`--compare`) прежде чем переходить.
Перепроверить через 1–2 недели (новая llama.cpp, новые версии файлов).

Команда запуска с MTP:

```bash
~/programs/llama.cpp/build/bin/llama-server \
  -m ~/models/Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-Q4_K_XL-00001-of-00002.gguf \
  --host 0.0.0.0 --port 8085 --n-cpu-moe 28 -ot "per_layer_token_embd=CPU" -c 16384 --flash-attn on \
  --threads 6 --jinja --cache-type-k q8_0 --cache-type-v q8_0 --parallel 1 --reasoning off --no-mmproj \
  --spec-type draft-mtp
```

---

## Облачные модели (изучено 24.12.2026, не запускали)

booktr умеет переводить через облачных провайдеров с OpenAI-совместимым API (см. README, «Облачные провайдеры»):
`--url`, `--model`, ключ в `BOOKTR_API_KEY`, переводить с `--compare ИМЯ`. В конце перевода booktr пишет
токены и цену; для локальной модели — «если бы переводили через DeepSeek V4.1 Flash на OpenRouter».

### Сколько токенов уходит на книгу

Замер на «Тяжёлом дне» (≈2700 слов, ru→en, словарь уже был): отправлено 7 709, получено 4 593 токена, 3 запроса.
Роман ≈100 тыс. слов (в 37 раз больше) + проход словаря (вся книга отправляется ещё раз) —
**≈450 тыс. отправленных + ≈200 тыс. полученных токенов, 100–200 запросов**. `--edit-pass` — примерно вдвое больше.

### Цены (на 24.12.2026, $ за 1 млн токенов: отправленные / полученные)

| Модель | Где | Цена | Роман ≈ |
|---|---|---|---|
| DeepSeek V4.1 Flash | OpenCode Zen (скидка 60%) | 0.12 / 0.48 | **$0,15** |
| DeepSeek V4.1 Flash | OpenRouter | 0.30 / 1.20 (у разных хостеров 0.15–0.375 / 0.60–1.50) | $0,40 |
| DeepSeek V4 Pro | OpenCode Zen | 1.74 / 3.48 | $1,50 |
| GLM 5.3 | OpenCode Zen (скидка 60%) | 0.56 / 1.76 | $0,60 |
| Kimi K3 | OpenCode Zen | 3 / 15 | $4,40 |
| Qwen3.8 Max | OpenCode Zen | 2 / 6 | $2,10 |

Для сравнения — локальная модель: роман ≈1,5 ч видеокарты на ~200 Вт ≈ 0,3–0,4 кВт·ч, те же центы.

Адреса (`--url`):
- OpenRouter: `https://openrouter.ai/api/v1/chat/completions`, модель вида `deepseek/deepseek-v4.1-flash`;
- OpenCode Zen: `https://opencode.ai/inference/openai/v1/chat/completions`, модель вида `deepseek-v4.1-flash`
  (id — на https://opencode.ai/docs/zen). Бесплатные `*-free` модели Zen работают только внутри самого OpenCode.

### Подписка OpenCode Go ($10/мес, Go Plus $40) против оплаты за токены

У каждой модели в Go — лимит запросов за 5 часов и месячный лимит. Роман ≈100–200 запросов:

| Модель в Go | Запросов за 5 ч | Роман |
|---|---|---|
| Kimi K3 | ~98 | не влезает |
| Qwen3.8 Max, Gemini 4 Argon | ~140–160 | впритык |
| DeepSeek V4 Pro | ~1 040 | с запасом |
| DeepSeek V4.1 Flash | ~43 300 | без ограничений на практике |

Только ради переводов подписка не окупается: на Flash за токены нужно ~60 романов в месяц, на V4 Pro — ~7.
Смысл в подписке есть, если она нужна для кодинга в OpenCode — тогда переводы идут в её рамках.

### Облако или локальная модель

- облако: скорее всего лучше качество на сложном тексте, роман за 10–20 мин, компьютер свободен;
- локальная (heretic): без цензуры (облако может отказать по модерации — booktr оставит абзац в оригинале —
  или смягчить перевод), приватно (книги, рабочий код), без интернета и без зависимости от цен и сервиса.

Кандидаты для пробы через `--compare` (начало одной книги): DeepSeek V4 Pro (качество), DeepSeek V4.1 Flash
(дёшево, без лимитов). Источники цен: https://opencode.ai/docs/zen, https://opencode.ai/console/go,
https://openrouter.ai/deepseek/deepseek-v4.1-flash. Цены и скидки меняются — сверять перед использованием.

## Ссылки: карточки и скачивание

Прямые ссылки скачивания открываются в браузере или качаются командой
`wget -c -P ~/models "<ссылка>"` (`-c` — докачка после обрыва). Размеры — на 11.12.2026.

### Qwen3.6

**Наша модель (ранняя версия llmfan46), точная копия по sha256** — карточка: https://huggingface.co/TopherAU/Qwen3.6-35B-A3B-uncensored-heretic-GGUF
  (исходная модель автора: https://huggingface.co/llmfan46/Qwen3.6-35B-A3B-uncensored-heretic)

- Q4_K_M, 21,17 ГБ: https://huggingface.co/TopherAU/Qwen3.6-35B-A3B-uncensored-heretic-GGUF/resolve/main/Qwen3.6-35B-A3B-uncensored-heretic-Q4_K_M.gguf

**llmfan46 heretic — обновлённая версия (с 29.05.2026)** — карточка: https://huggingface.co/llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-GGUF

- Q4_K_M, 21,23 ГБ: https://huggingface.co/llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-GGUF/resolve/main/Qwen3.6-35B-A3B-uncensored-heretic-Q4_K_M.gguf

**llmfan46 heretic Native-MTP-Preserved — следующий кандидат** — карточка: https://huggingface.co/llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-GGUF

- Q4_K_M, 21,78 ГБ: https://huggingface.co/llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-GGUF/resolve/main/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-Q4_K_M.gguf
- Q4_K_S, 20,43 ГБ (если не хватит места): https://huggingface.co/llmfan46/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-GGUF/resolve/main/Qwen3.6-35B-A3B-uncensored-heretic-Native-MTP-Preserved-Q4_K_S.gguf

**HauhauCS Aggressive — запасной, если начнутся отказы** — карточка: https://huggingface.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive

- Q4_K_P, 23,42 ГБ: https://huggingface.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive/resolve/main/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_P.gguf
- Q4_K_M, 21,17 ГБ: https://huggingface.co/HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive/resolve/main/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf

**huihui-ai abliterated (MTP)** — карточка: https://huggingface.co/huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated-MTP-GGUF

- Q4_K, 21,71 ГБ: https://huggingface.co/huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated-MTP-GGUF/resolve/main/Huihui-Qwen3.6-35B-A3B-abliterated-ggml-model-Q4_K.gguf

**Bahushruth abliterated-v4** — карточка: https://huggingface.co/Bahushruth/Qwen3.6-35B-A3B-abliterated-v4-GGUF
  (карточка с описанием метода: https://huggingface.co/Bahushruth/Qwen3.6-35B-A3B-abliterated-v4)

- Q4_K_M, 21,17 ГБ: https://huggingface.co/Bahushruth/Qwen3.6-35B-A3B-abliterated-v4-GGUF/resolve/main/Qwen3.6-35B-A3B-abliterated-v4-Q4_K_M.gguf

### Qwen4 (у многофайловых моделей качать все части в одну папку, запускать с первой)

**OS-Software Heretic-v3 — выбор №1 без цензуры** — карточка: https://huggingface.co/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF

- UD-Q4_K_XL, часть 1 (модель), 24,72 ГБ: https://huggingface.co/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF/resolve/main/Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-Q4_K_XL-00001-of-00002.gguf
- UD-Q4_K_XL, часть 2 (n-граммы), 11,52 ГБ: https://huggingface.co/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF/resolve/main/Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-Q4_K_XL-00002-of-00002.gguf

**OpenUncensored — запасной без цензуры** — карточка: https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF

- Q4_K_M, 36,01 ГБ: https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF/resolve/main/Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf
- MTP-черновик Q4_K_M, 1,29 ГБ (необязательно): https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF/resolve/main/mtp-Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf

**unsloth — оригинал (с цензурой), самый популярный** — карточка: https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF
  (карточка оригинала: https://huggingface.co/Qwen/Qwen4-35B-A3B)

- UD-Q4_K_M, часть 1, 23,66 ГБ: https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf
- UD-Q4_K_M, часть 2 (n-граммы), 11,52 ГБ: https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf

**ggml-org — официальная конвертация (с цензурой), без imatrix** — карточка: https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF

- Q4_K_M, часть 1, 0,01 ГБ: https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF/resolve/main/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf
- Q4_K_M, часть 2, 27,99 ГБ: https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF/resolve/main/Qwen4-35B-A3B-Q4_K_M-00002-of-00003.gguf
- Q4_K_M, часть 3, 4,90 ГБ: https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF/resolve/main/Qwen4-35B-A3B-Q4_K_M-00003-of-00003.gguf
- MTP Q4_0, 1,09 ГБ (необязательно): https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF/resolve/main/mtp-Qwen4-35B-A3B-Q4_0.gguf

**AtomicChat Uncensored** — карточка: https://huggingface.co/AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF

- AD-Q4_K_M, часть 1, 24,50 ГБ: https://huggingface.co/AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF/resolve/main/Qwen4-35B-A3B-Uncensored-AD-Q4_K_M-00001-of-00002.gguf
- AD-Q4_K_M, часть 2 (n-граммы), 14,08 ГБ: https://huggingface.co/AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF/resolve/main/Qwen4-35B-A3B-Uncensored-AD-Q4_K_M-00002-of-00002.gguf

**synthetic0x Heretic — не брать (просел русский)** — карточка: https://huggingface.co/synthetic0x/Qwen4-35B-A3B-Heretic-GGUF

- Q4_K_M, 36,01 ГБ: https://huggingface.co/synthetic0x/Qwen4-35B-A3B-Heretic-GGUF/resolve/main/Qwen4-35B-A3B-Heretic-Q4_K_M.gguf

**nokeepai Unbound — не брать** — карточка: https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF

- Q4_K_M, часть 1, 23,23 ГБ: https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF/resolve/main/Q4_K_M/Qwen4-35B-A3B-Unbound-Q4_K_M-00001-of-00002.gguf
- Q4_K_M, часть 2, 14,08 ГБ: https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF/resolve/main/Q4_K_M/Qwen4-35B-A3B-Unbound-Q4_K_M-00002-of-00002.gguf

**dealignai UNCENSORED — не брать** — карточка: https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF

- Q4_K_M, 37,45 ГБ: https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF/resolve/main/Qwen4-35B-A3B-Q4_K_M.gguf

---

## Сервер llama.cpp

- Сборка: `cmake -B build -DGGML_CUDA=ON -DGGML_NATIVE=ON -DCMAKE_BUILD_TYPE=Release '-DCMAKE_BUILD_RPATH=$ORIGIN'`,
  `cmake --build build -j 6 --target llama-server`. С `$ORIGIN` папку можно переносить.
- С новых версий `--no-mmap` убран, вместо него `--load-mode none`.
- Железо, на котором мерили: RTX 3060 12 ГБ, Ryzen 5 7500F (6 ядер), 32 ГБ RAM, NVMe.

Выводы по параметрам:
- `--threads` = числу физических ядер (6), а не потоков (12): +25% скорости.
- `--n-cpu-moe N` без `--load-mode none`: скорость та же, но эксперты лежат в файловом кэше,
  система может их вытеснить вместо того, чтобы убить сервер при нехватке памяти.
- Кэш `q8_0`/`q4_0`: в новых версиях перед сжатием кэша автоматически применяется поворот Адамара
  (часть идеи TurboQuant); полноценных типов TurboQuant в основном llama.cpp нет.
- `repeat_penalty` для перевода вреден; booktr сам передаёт `repeat_penalty: 1.0`, `temperature` и `top_p`
  в каждом запросе, поэтому эти настройки сервера на перевод не влияют.

Основная команда для перевода:

```bash
~/programs/llama.cpp/build/bin/llama-server -m ~/models/Qwen3.6-35B-A3B-uncensored-heretic-Q4_K_M.gguf \
  --host 0.0.0.0 --port 8085 --n-cpu-moe 22 -c 16384 --flash-attn on --threads 6 \
  --jinja --cache-type-k q8_0 --cache-type-v q8_0 --parallel 1 --reasoning off --no-mmproj
```

## Как сравнить новую модель

См. раздел «Как сравнить новую модель» в `books/baseline-qwen3.6-2026-12-11/README.md`:
перевести «Искры надежды» с тем же словарём, прогнать `booktr check` и `metric.py`,
сравнить абзацы #51 и #76 и замерить скорость на «Тяжёлом дне».
