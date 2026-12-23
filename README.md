# «Новости Германии» — бот, который сам присылает свежие новости в Telegram

Каждые ~10 минут бот проверяет источники и присылает в Telegram новое про AfD:
WELT, Apollo News, Tichys Einblick, Junge Freiheit, MDR Sachsen-Anhalt;
через Google News ещё BILD, NIUS, t-online и все остальные немецкие СМИ;
новые видео на YouTube у Kosubek, Ben Berndt (Ungeskriptet), NIUS,
AfD-Fraktion, Deutschland-Kurier, BILD, WELT TV, Land Sachsen-Anhalt и phoenix.

Каждая новость приходит с переводом заголовка на русский 🇷🇺 и оригиналом 🇩🇪.
Плюс публичные Telegram-каналы (Deutschland-Kurier и др. — туда политики дублируют посты из X и Instagram).

Работает бесплатно на GitHub, даже когда твой ноутбук выключен.
Источники и ключевые слова меняются в файле `config.yaml`.

X и Instagram напрямую бот не читает: без входа в аккаунт они ничего не отдают, а вход ботом — прямой путь к бану. Поэтому берём то же самое через Telegram-каналы, Google News и YouTube. TikTok проверяю я сам.

---

## Настройка (один раз, ~10 минут)

### 1. Создай бота в Telegram
1. В Telegram найди **@BotFather** → «Start» → напиши `/newbot`.
2. Имя: `Новости Германии`. Ник: например `novosti_germanii_bot` (должен кончаться на `bot`).
3. BotFather пришлёт **токен** вида `1234567890:AA...`. Это пароль бота:
   никому его не показывай и не пиши в чат. Он нужен только в шаге 3.
4. Открой своего нового бота и нажми **Start** (иначе он не сможет тебе писать).

### 2. Узнай свой chat id
1. Найди в Telegram **@userinfobot** → «Start».
2. Он ответит числом `Id: 123456789`. Это твой chat id.

### 3. Залей бота на GitHub
1. Зайди на github.com, войди или зарегистрируйся.
2. Справа вверху «+» → **New repository** → имя `novosti-germanii` → выбери **Public**
   (так GitHub бесплатен без лимитов; токен при этом всё равно скрыт) → **Create repository**.
3. На странице репозитория: **uploading an existing file** → перетащи ВСЕ файлы из
   архива (включая папку `.github`) → **Commit changes**.
   Если папка `.github` не перетащилась: «Add file → Create new file», в имени напиши
   `.github/workflows/radar.yml` и вставь текст из файла `radar.yml`.
4. **Settings → Secrets and variables → Actions → New repository secret**:
   - Name `TG_TOKEN`, Secret — токен от BotFather;
   - ещё один: Name `TG_CHAT`, Secret — твой chat id из шага 2.
5. Вкладка **Actions** → если просит, нажми «I understand… enable» →
   слева **Novosti Germanii** → **Run workflow**.

Через минуту бот напишет «✅ Новости Германии запущены». Дальше он присылает только новое.

## Как я этим пользуюсь
На каждой проверке я открываю чат с ботом у тебя в Telegram Web и выбираю из
пришедшего самое сильное для роликов. Тебе ничего пересылать не надо.

## Если что-то не так
- Пишет слишком много: убери лишние слова из `keywords` или поставь `filter: true` у канала.
- Не приходят видео какого-то YouTube-канала: проверь его @ник в `config.yaml`.
- Остановить бота: Actions → Novosti Germanii → «…» → **Disable workflow**.
