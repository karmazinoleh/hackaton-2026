const ENGLISH_TEXT: Record<string, string> = {
  Олег: 'Oleg',
  Аліса: 'Alice',
  Марк: 'Mark',
  'Марк (гість)': 'Mark (Guest)',

  'Датчик руху (хол)': 'Motion Sensor (Hallway)',
  Присутність: 'Presence Sensor',
  'Вхідні двері': 'Front Door',
  'Лічильник електроенергії': 'Electricity Meter',
  'Лічильник води': 'Water Meter',
  'Домашня батарея (5 кВт·год)': 'Home Battery (5 kWh)',
  'Світло (кухня)': 'Kitchen Light',
  Кавоварка: 'Coffee Machine',
  'Розетка (чайник)': 'Kettle Outlet',
  Бойлер: 'Boiler',
  'Світло (ванна)': 'Bathroom Light',
  'Пральна машина': 'Washing Machine',
  'Температура (ванна)': 'Bathroom Temperature',
  'Вікно (ванна)': 'Bathroom Window',
  'Світло (вітальня)': 'Living Room Light',
  'Ялинкові гірлянди': 'Christmas Lights',
  'Колонка (вітальня)': 'Living Room Speaker',
  'Телевізор (вітальня)': 'Living Room TV',
  'Розетка (ТВ)': 'TV Outlet',
  'Обігрівач (вітальня)': 'Living Room Heater',
  'Датчик руху (вітальня)': 'Motion Sensor (Living Room)',
  'Температура (вітальня)': 'Living Room Temperature',
  'Вікно (вітальня)': 'Living Room Window',
  'Світло (спальня)': 'Bedroom Light',
  'Температура (спальня)': 'Bedroom Temperature',
  'Вікно (спальня)': 'Bedroom Window',
  'Розумний холодильник': 'Smart Fridge',

  // A8: слоти доби AI-кухаря (легасі-рядки БД до локалізації)
  'Сніданок': 'Breakfast', 'Обід': 'Lunch', 'Вечеря': 'Dinner', 'Перекус': 'Snack',

  // A3-типи (легасі-рядки БД до локалізації)
  'Термостат (спальня)': 'Thermostat (Bedroom)',
  'Кондиціонер (вітальня)': 'Air Conditioner (Living Room)',
  'Тепла підлога (ванна)': 'Underfloor Heating (Bathroom)',
  'Чайник': 'Kettle',
  'Робот-пилосос': 'Robot Vacuum',
  'Зволожувач (спальня)': 'Humidifier (Bedroom)',
  'Посудомийка': 'Dishwasher',
  'Штори (вітальня)': 'Curtains (Living Room)',
  'Гаражні двері': 'Garage Door',
  'Вологість (спальня)': 'Humidity (Bedroom)',
  'CO₂ (спальня)': 'CO₂ (Bedroom)',

  Різдво: 'Christmas',
  'Тепле золотаве світло, гірлянди, колядки, какао й «Один вдома».':
    'Warm golden lights, Christmas lights, carols, cocoa, and Home Alone.',
  'Романтичний вечір': 'Romantic Evening',
  'Тьмяне червоне світло, smooth-jazz, латте і комедія на екрані.':
    'Dim red lighting, smooth jazz, latte, and a comedy on screen.',
  'Кінонічь': 'Movie Night',
  'Тьмяна підсвітка, саундтреки, еспресо — і бойовик на великому екрані.':
    'Dim lighting, soundtracks, espresso, and an action movie on the big screen.',
  Свято: 'Party',
  'Яскраве рожеве світло, party-плейлист і енергія на всю гостину.':
    'Bright pink lighting, a party playlist, and energy for the whole living room.',
  'Лінива неділя': 'Lazy Sunday',
  'Мʼяке тепле світло, lo-fi, капучино і улюблений серіал.':
    'Soft warm lighting, lo-fi, cappuccino, and a favorite TV series.',

  'G12w день/ніч': 'G12w day/night',
  'G11 однотарифний': 'G11 single-rate',
  'G12d 3-зонний': 'G12d three-zone',
  'Жорстка межа бойлера (безпека)': 'Boiler safety limit',
  'Відкрите вікно -> обігрівач вимкнено': 'Open window → heater off',
  'Економія вдень (робочий день)': 'Daytime savings (weekdays)',
  'Вечірнє світло у вітальні (19:00)': 'Living room evening lights (19:00)',
}

// Dynamic legacy names (rules created by an older optimizer build carry a
// date/anchor in the title, so they cannot be listed as exact strings).
const ENGLISH_PATTERNS: [RegExp, string][] = [
  [/^Оптимальний нагрів бойлера (\d{4}-\d{2}-\d{2}) \(([a-z]+)\)$/,
    'Optimized boiler heating $1 ($2)'],
  [/^Оптимальне прання (\d{4}-\d{2}-\d{2})$/, 'Optimized wash $1'],
  [/^Заряд батареї$/, 'Battery charge'],
  [/^Кінець заряду батареї$/, 'Battery charge end'],
  [/^Розряд батареї у пік$/, 'Battery discharge at peak'],
  [/^Кінець розряду батареї$/, 'Battery discharge end'],
  [/^Обігрів просто перед попитом обійшовся б у ~([\d.]+) PLN \(τ≈(\d+) хв\) — економія ~([\d.]+) PLN\.$/,
    'Heating just before demand would cost ~$1 PLN (τ≈$2 min) — saving ~$3 PLN.'],
  [/^Заряд батареї на (\d{4}-\d{2}-\d{2})$/, 'Battery charge on $1'],
]

export function englishText(value: unknown): string {
  if (typeof value !== 'string') return String(value ?? '')
  const exact = ENGLISH_TEXT[value]
  if (exact) return exact
  for (const [re, replacement] of ENGLISH_PATTERNS) {
    if (re.test(value)) return value.replace(re, replacement)
  }
  return value
}

export function englishRole(role: string): string {
  const roles: Record<string, string> = {
    owner: 'Owner', member: 'Member', guest: 'Guest', full: 'Full access',
  }
  return roles[role] ?? role
}

export function englishError(value: unknown, fallback: string): string {
  const text = englishText(value)
  return /[\u0400-\u04FF]/.test(text) ? fallback : text
}

// Розгортання помилки API у людський текст: string detail (401/403/404) ·
// VALIDATION_FAILED {detail:{errors[]}} (конвенція проєкту) ·
// pydantic 422 {detail:[{msg}]} · {errors[]} старого шейпу.
export function apiErrorText(e: unknown, fallback: string): string {
  const d = (e as any)?.data
  const detail = d?.detail
  const errors = Array.isArray(detail)
    ? detail.map((x: any) => x?.msg ?? String(x)).join('; ')
    : Array.isArray(detail?.errors)
      ? detail.errors.join('; ')
      : Array.isArray(d?.errors)
        ? d.errors.join('; ')
        : null
  if (errors) return englishError(errors, fallback)
  if (typeof detail === 'string') return englishError(detail, fallback)
  return fallback
}

export function englishPrompt(value: unknown): string {
  if (typeof value !== 'string') return String(value ?? '')
  const precheck = value.match(/^Правило «(.+)» спрацює о ([\d:]+)\. Типовий контекст \((.*)\) не збігається з поточним \((.*)\)\. Виконати все одно\?$/)
  if (precheck) {
    return `Rule “${englishText(precheck[1])}” is scheduled for ${precheck[2]}. ` +
      `The usual context (${precheck[3]}) differs from the current context (${precheck[4]}). Execute anyway?`
  }
  const arbitration = value.match(/^Правило «(.+)»: контекст суперечить типовій поведінці\..*Виконати\?$/)
  if (arbitration)
    return `Rule “${englishText(arbitration[1])}” differs from its usual context. How should the system proceed?`
  return englishText(value)
}

// ── Optimizer / planner text (legacy backend compatibility) ─────────────
// Planner output is generated on the backend, but an older running instance
// may still return Ukrainian strings. These patterns keep the playground and
// reports English without changing any API contracts.

const OPTIMIZER_TEXT: Record<string, string> = {
  'Запит неможливий: вище фізичного максимуму 85°C.':
    'Request impossible: above the physical maximum of 85°C.',
  'План не потрібен: бойлер нагрітий.':
    'No plan needed: the boiler is already hot.',
  'Придатного вікна нема — див. причини відсіювання.':
    'No feasible window — see rejection reasons.',
  'Смуги плану не покривають вікно заряду.':
    'Plan bands do not cover the charging window.',
  'Заряд неможливий: непокриті смуги.':
    'Charging is impossible: uncovered bands.',
  'Смуги плану не покривають вікно прання.':
    'Plan bands do not cover the washing window.',
  'Прання неможливе: непокриті смуги.':
    'Washing is impossible: uncovered bands.',
}

const OPTIMIZER_RULES: [RegExp, string][] = [
  // boiler — final explanation and diagnostics
  [/^Гріти о (\d{2}:\d{2}) до (\d+)°C \(~(\d+) хв, ([\d.]+) кВт·год\): на момент попиту (\d{2}:\d{2}) вода буде ([\d.]+)°C\.?$/,
    'Heat at $1 to $2°C (~$3 min, $4 kWh): water reaches $6°C by demand at $5.'],
  [/^Запитана (\d+)°C вища за фізичний максимум бойлера (\d+)°C — бойлер не віддасть більше\.$/,
    'Requested $1°C exceeds the boiler’s physical maximum of $2°C — it cannot deliver more.'],
  [/^Бойлер уже майже на запитаній температурі: ([\d.]+)°C при запитаних (\d+)°C — «запасне» тепло не купуємо, воно витікає без споживача\.$/,
    'The boiler is already close to the requested temperature ($1°C vs $2°C) — extra heat would just cool unused.'],
  [/^Жоден слот у вікні не доставляє запитану t°C: (.+)$/,
    'No slot in the window delivers the requested temperature: $1'],
  [/^Вартість ([\d.]+) PLN — найдешевша серед (\d+) придатних слотів \(ціна × кВт·год, перетин тарифних меж пораховано\)\.$/,
    'Cost of $1 PLN is the lowest among $2 feasible slots (price × kWh, including tariff boundary crossings).'],
  [/^Нагрів (\d{2}:\d{2})–(\d{2}:\d{2}) перетинає смуги тарифів: (.+)\.$/,
    'Heating from $1 to $2 crosses tariff bands: $3.'],
  [/^Усе нагрівне вікно (\d{2}:\d{2})–(\d{2}:\d{2}) в одній смузі по ([\d.]+) PLN\/кВт·год\.$/,
    'The whole heating window $1–$2 is in one band at $3 PLN/kWh.'],
  [/^Компенсація остигання: закінчимо нагрів на ([\d.]+)°C, щоб о (\d{2}:\d{2}) мати запитані (\d+)°C \(фактично ([\d.]+)°C\)\.$/,
    'Cooling compensation: heating ends at $1°C to deliver $3°C at $2 (estimated $4°C).'],
  [/^Дешевший слот (\d{2}:\d{2}) \(([\d.]+)\) відкинуто: (.+)\.$/,
    'Cheaper slot $1 ($2) rejected: $3.'],
  [/^Гроші: база \(нагрів просто перед попитом\) ~([\d.]+) PLN проти плану ([\d.]+) PLN — економія ~([\d.]+) PLN\.$/,
    'Cost: baseline (heat just before demand) ~$1 PLN vs plan $2 PLN — saving ~$3 PLN.'],
  // battery
  [/^Гроші: база \(вечір напросто\) ~([\d.]+) PLN проти заряду ([\d.]+) PLN — економія ~([\d.]+) PLN\.$/,
    'Cost: baseline (evening as-is) ~$1 PLN vs charge $2 PLN — saving ~$3 PLN.'],
  [/^Заряд ([\d.]+) кВт·год о (\d{2}:\d{2}) \((.+)\); втрати round-trip η=([\d.]+) вже враховані в об'ємі заряду\.$/,
    'Charge $1 kWh at $2 ($3); round-trip losses η=$4 are included in the charge amount.'],
  [/^Розряд з (\d{2}:\d{2}) покриє ~([\d.]+) кВт·год вечірнього піку — нетто лічильник зменшиться\.$/,
    'Discharge from $1 covers ~$2 kWh of the evening peak — the net meter reading drops.'],
  [/^Заряд о (\d{2}:\d{2}) \(([\d.]+) PLN\), розряд з (\d{2}:\d{2}) покриє вечірній пік\./,
    'Charge at $1 ($2 PLN), discharge from $3 covers the evening peak.'],
  [/\s*Втрати round-trip η=([\d.]+) вже враховані в об'ємі заряду\. Проти покупки вечора напросто \(~([\d.]+) PLN\) — економія ~([\d.]+) PLN\./,
    ' Round-trip losses η=$1 are included in the charge amount. Compared with buying evening usage from the grid (~$2 PLN), saves ~$3 PLN.'],
  // washer
  [/^Гроші: база \(звичне (\d{2}:\d{2})\) ~([\d.]+) PLN проти ([\d:]+) ([\d.]+) PLN — економія ~([\d.]+) PLN\.$/,
    'Cost: baseline (usual $1) ~$2 PLN vs $3 at $4 PLN — saving ~$5 PLN.'],
  [/^Прання о (\d{2}:\d{2}) \((.+)\), готове до (\d{2}:\d{2}) — раніше дедлайну (\d{2}:\d{2})\.$/,
    'Wash at $1 ($2), ready by $3 — before the $4 deadline.'],
  [/^Прання о (\d{2}:\d{2}) \(([\d.]+) PLN\) замість звичайного (\d{2}:\d{2}) \(~([\d.]+) PLN\) — економія ~([\d.]+) PLN; готове до (\d{2}:\d{2})\.$/,
    'Wash at $1 ($2 PLN) instead of the usual $3 (~$4 PLN) — saving ~$5 PLN; ready by $6.'],
  [/^Прання о (\d{2}:\d{2}) \(([\d.]+) PLN\) замість звичого (\d{2}:\d{2}) \(~([\d.]+) PLN\)\.$/,
    'Wash at $1 ($2 PLN) instead of the usual $3 (~$4 PLN).'],
  // input sources
  [/^стан бойлера: ([\d.]+)°C$/, 'Boiler state: $1°C'],
  [/^запитана t°C на момент попиту: (\d+)°C$/, 'Requested temperature at demand time: $1°C'],
  [/^якір попиту: (\d{2}:\d{2}) \(DEMAND_ANCHORS\)$/, 'Demand anchor: $1 (DEMAND_ANCHORS)'],
  [/^тарифні смуги плану: (\d+) шт\.$/, 'Plan tariff bands: $1'],
  [/^максимум нагріву (\d+)°C, охолодження k=([\d.]+)\/год, дзеркало тіку девайса по-хвилинно$/,
    'Max heating $1°C, cooling k=$2/h, mirror of the device tick per minute'],
  [/^об'єм ([\d.]+) л, потужність ([\d.]+) Вт \(конфіг девайса\)$/,
    'Volume $1 L, power $2 W (device config)'],
  [/^прогноз вечірнього споживання: ([\d.]+) кВт·год$/, 'Evening consumption forecast: $1 kWh'],
  [/^round-trip η=([\d.]+) \(сталі втрати, не залежать від часу\)$/,
    'Round-trip η=$1 (constant losses, time-independent)'],
  [/^потужність заряду (\d+) Вт \(конфіг девайса\)$/, 'Charge power $1 W (device config)'],
  [/^ємність ([\d.]+) кВт·год \(конфіг девайса\)$/, 'Capacity $1 kWh (device config)'],
  [/^якір: вечірній пік (\d{2}:\d{2}), розряд (\d+) год$/, 'Anchor: evening peak $1, discharge $2 h'],
  [/^програма (\d+) хв × (\d+) Вт$/, 'Program $1 min × $2 W'],
  [/^якорь: «готове до (\d{2}:\d{2})»$/, 'Anchor: “ready by $1”'],
  [/^база: звичка мешканців (\d{2}:\d{2}) \(occupants\.py\)$/, 'Baseline: resident habit $1 (occupants.py)'],
  // labels
  [/^нагрів просто перед попитом$/, 'Heat just before demand'],
  [/^звичне прання (\d{2}:\d{2})$/, 'Usual wash at $1'],
  [/^вечірній пік напросто \((\d+) год\)$/, 'Evening peak as-is ($1 h)'],
  // reject reasons
  [/^не встигає прогрітись до попиту$/, 'not enough time to heat before demand'],
  [/^нагрівне вікно виходить за смуги плану$/, 'heating window falls outside plan bands'],
  [/^старт поза смугами плану$/, 'starts outside plan bands'],
  [/^досяжно лише ([\d.]+)°C$/, 'only reaches $1°C'],
  [/^виходить за смуги плану$/, 'outside plan bands'],
  [/^рівна вартість — пізніший слот виграє( \(менше втрат\))?$/, 'Same cost — later slot wins (less heat loss)'],
  [/^дорожчий слот$/, 'More expensive slot'],
  [/^навіть з максимуму (\d+)°C остигне до ([\d.]+)°C < (\d+)$/, 'even at max $1°C it cools to $2°C < $3'],
]

export function englishOptimizerText(value: unknown): string {
  if (typeof value !== 'string') return String(value ?? '')
  const exact = OPTIMIZER_TEXT[value]
  if (exact) return exact
  let text = value
  for (const [re, replacement] of OPTIMIZER_RULES) text = text.replace(re, replacement)
  // Reject-summary fragments used inside "no feasible window" explanations.
  text = text
    .replace(/не встигає:/g, 'not enough time:')
    .replace(/навіть з максимуму 85°C не дотягне/g, 'cannot reach even at max 85°C')
    .replace(/поза смугами плану/g, 'outside plan bands')
    .replace(/,\s*інше:/g, ', other:')
  // Units and leftover fragments from partially matched sentences.
  text = text
    .replace(/PLN\/кВт·год/g, 'PLN/kWh')
    .replace(/кВт·год по/g, 'kWh at')
    .replace(/кВт·год/g, 'kWh')
    .replace(/кВт/g, 'kW')
    .replace(/(\d) Вт\b/g, '$1 W')
    .replace(/(\d) л\b/g, '$1 L')
    .replace(/(\d) год\b/g, '$1 h')
    .replace(/(\d) хв\b/g, '$1 min')
  return englishText(text)
}
