"""What someone can't or won't eat, in one place: the words people write, the words of the bot's own menu, and the names
dishes have in a restaurant. The questionnaire, the chat and a photographed menu all read from here.

It reads broadly on purpose. A dish left out by mistake costs a question; one left in may be an allergy. It is still only
a list of words: whoever has an allergy asks the place.
"""
from __future__ import annotations

import re

_W = r"(?<![א-ת])[ובלהמכש]{0,2}"  # the start of a Hebrew word, after up to two one-letter prefixes (ולביצים)
_E = r"(?![א-ת])"             # its end

# Names of dishes and ingredients, by what is in them or usually is.
MENU = {
    "nuts": rf"אגוז|בוטנ|בוטן|שקד|קשיו|פיסטוק|{_W}לוז{_E}|פקאן|מקדמי|צנובר|נוטלה|נוגט|מרציפ|פרלינ|פסטו|פא?ד ?תאי|סאטה|סאטי|סאטאי|קונג ?פאו|בקלאו"
            r"|כנאפה|חלבה|מוסלי|גרנולה|רומסקו|דוקה|מסאמן|קורמה|חלווה|גאדו|במבה|קדאיף|מוחמרה|וולדורף|ביסקוטי|(?<!coco)(?<!do)nut(?!meg|rit)|almond|cashew|pistachio|pecan|pesto|pad ?thai|satay|kung ?pao"
            r"|baklava|marzipan|praline|granola|muesli|romesco|dukkah|knafeh|massaman|korma|macadamia|gado|kadaif|muhammara|waldorf|biscotti",
    "fish": rf"{_W}דג(?:ים|י)?{_E}|דניס|לברק|{_W}בורי{_E}|אמנון|{_W}מוסר{_E}|פורל|סרדינ|סרדין|אנשוב|הרינג|מטיאס|סביצ|סשימי|סושי|פוקה|סלמון|טונה|לוקוס"
            rf"|פלמידה|מקרל|בקלה|קרפיון|הליבוט|הילבוט|איקרה|איקורה|קוויאר|פיש|ברמונדי|מושט|אונאגי|ניגירי|מאקי|צלופח|טרוטה|חריימה|איגרא|לקרדה|fish|salmon|tuna|sea ?bass|bream|\bcod\b|anchov|herring|ceviche|sashimi|sushi|\bpoke\b"
            r"|mackerel|trout|halibut|caviar|sardine|barramundi|branzino|unagi|snapper|nigiri|\bmaki|amberjack|\beel\b|\blox\b|\broe\b",
    "seafood": r"פירות ים|שרימפ|חסילונ|קלמרי|סרטנ|סרטן|לובסטר|מולים|צדפ|תמנון|פאייה|סקאלופ|סקלופ|סורימי|בויאבז|גמברי|לנגוסט|פרוטי די מארה|shrimp|prawn|calamari|squid|crab|lobster|mussel"
               r"|\bclam|oyster|octopus|scallop|paella|seafood|surimi|scampi|langoust|gamber|bouillabaisse|frutti di mare",
    "cheese": rf"גבינ|פרמז|פרמיג|מוצרל|{_W}פטה{_E}|חלומי|צ'?דר|צ'?יז|ריקוטה|מסקרפונ|קוטג|גאודה|רוקפור|קממבר|בולגרית|צפתית|לא?בנה|פיצה|פיצת|לזני|לזנה"
              r"|קרבונרה|אלפרדו|גרטן|קיסר|בורטה|קשקבל|פניר|ריזוטו|פונדו|מוקרם|סטרצ'?טלה|קצ'?ו|צהובה|cheese|feta|mozzarella|parm|halloumi|cheddar|ricotta|mascarpone|gouda|lab[ae]ne|pizza|lasagn|carbonara|alfredo|gratin|caesar|burrata|\bbrie\b|paneer|risotto|fondue|formaggi|stracciatella|cacio|pecorino",
    "gluten": rf"פסטה|פיצה|פיצת|לחם|לחמ|{_W}פית(?:ה|ות){_E}|באגט|כריך|סנדוויץ|טוסט|קרוטונ|פנקו|שניצל|נודלס|אטריות|ראמן|רמן|אודון|פוקצ|בורקס|בורגר|ספגטי|פטוצ"
              rf"|{_W}פנה{_E}|רביולי|ניוקי|לזני|לזנה|קוסקוס|בורגול|פתית|פריקה|טאבולה|קובה|קריספי|פריך|מטוגנ|מטוגן|טמפורה|בצק|{_W}קיש{_E}|מאפה|מלאווח|ג'?חנון|לאפה"
              r"|טורטי|בוריטו|קסדי|פלאפל|סויה|טריאקי|גיוזה|דים ?סאם|קרפ|פנקייק|וופל|קציצ|שווארמה|סביח|קרואסון|בריוש|נאן|עוגה|עוגת|שיבולת|גרנולה|מוסלי|בירה|סולת|טבולה|לחוח|סייטן|בלינצ|חלה(?![א-ת])|ציפוי|פירורי|קנלוני|טליאטל|לינגוויני|פפרדל|פאפרדל|טורטליני|ארנצ|סמבוס|סיגר|{_W}פסטל{_E}|מפרום|קרעפל|שעור[הת]|כוסמין|אגרול|כיסונ|קורנדוג|קנטאקי|מאפינ|מאפין|עוגי|קאפקייק|וולינגטון"
              r"|bread|\bbun|burger|pasta|pizza|noodle|ramen|udon|crouton|panko|schnitzel|spaghetti|fettuc|penne|ravioli|gnocchi|lasagn|couscous|bulgur|tabbouleh"
              r"|sandwich|toast|\bwrap|tortilla|burrito|quesadilla|crispy|fried|tempura|pastry|\bpie\b|quiche|pancake|waffle|gyoza|dumpling|\bsoy|teriyaki|falafel|\bbeer|bagel"
              r"|brioche|croissant|\bnaan|meatball|breaded|granola|seitan|\bblintz|cannelloni|tagliatel|linguin|pappardel|tortellini|arancini|samosa|barley|spelt|egg ?roll|spring ?roll|onion ring|muffin|cookie|\bcake|\bdough",
    "egg": rf"ביצ|חבית|שקשוק|אומלט|בנדיקט|פריטט|מיונז|איולי|קיסר|קרבונרה|שניצל|פנקו|טמפורה|{_W}קיש{_E}|פנקייק|וופל|קרפ|טירמיסו|פא?ד ?תאי|סביח|טרטר|ראמן|רמן"
           r"|ביבימבאפ|קציצ|בריוש|פסטה טרייה|מרנג|הולנדייז|ניסואז|אגרול|סופלה|קרם קרמל|לביב|קאפקייק|מאפין|מאפינ|עוגה|עוגת|\beggs?\b|omelet|frittata|benedict|mayo|aioli|caesar|carbonara|schnitzel|panko|tempura|quiche|pancake|waffle|crepe|tiramisu|pad ?thai"
           r"|ramen|meatball|brioche|meringue|hollandaise|ni[cç]oise|fresh pasta|souffl|latke|fritter|cupcake|muffin|\bcake",
    "soy": r"סויה|טופו|טריאקי|אדממה|מיסו|טמפה|סושי|סשימי|נודלס|מוקפצ|מוקפץ|אסייתי|ראמן|רמן|פא?ד ?תאי|קונג ?פאו|הויסין|אגאדשי|פוק[הי]|\bsoy|tofu|teriyaki|edamame|\bmiso|tempeh|sushi"
           r"|noodle|stir.?fr|asian|ramen|hoisin|pad ?thai|agedashi|\bpoke\b",
    "sesame": r"טחינ|חומוס|חלבה|שומשום|פלאפל|סביח|זעתר|בייגל|שווארמה|סושי|הלבה|tahini|hummus|humus|halva|sesame|falafel|za'?atar|bagel|shawarma|sushi",
    "red": r"בקר|כבש|טלה|עגל|קבב|המבורגר|בורגר|סטייק|אנטריקוט|סינטה|פיקנ|אסאדו|נקניק|קציצ|שווארמה|פסטרמה|קורנביף|בולונז|מרגז|שישליק|טרטר|קרפצ|בריסקט|שפונדרה"
           r"|לחמג'?ו?ון|קובה|אוסובוקו|רוסטביף|צלעות|פילה(?! (?:של )?(?:סלמון|דג|אמנון|מושט|לברק|דניס|טונה|לוקוס|בס))|מעורב ירושלמי|וואגיו|מיטבול|ראגו|חמין|צ'?ולנט|בשר|לשון|beef|lamb|veal|kebab|burger|steak|shawarma|pastrami|corned|brisket|bolognes|meatball|sirloin|entrec|asado|merguez"
           r"|carpaccio|sausage|\bmeat|wagyu|lahmacun|rag[uù]|cholent|tongue",
    "poultry": r"עוף|עופות|פרגי|פולקע|הודו|שניצל|כנפי|אווז|ברווז|כבד|chicken|turkey|duck|goose|schnitzel|\bwings|liver",
    "pork": r"חזיר|בייקון|פנצ'?טה|פרושוטו|שינק|צ'?וריסו|פפרוני|סלמי|pork|bacon|pancetta|prosciutto|\bham\b|chorizo|pepperoni|salami|\bribs",
    "honey": r"דבש|honey",
}
MENU["dairy"] = MENU["cheese"] + (rf"|שמנת|חמא|בשמל|יוגורט|צזיקי|רוזה|פירה|גלידה|שייק|טירמיסו|קרואסון|בריוש|נאן|טיקה|ברולה|לאסי|ג'?לטו|{_W}קיש{_E}|מילפ|פנה ?קוטה|פנקוטה|הפוך|קפוצ|סופלה|קרמל|{_W}חלב{_E}|cream|butter(?!nut)|yogh?urt|tzatziki"
                                  r"|mashed|\bmilk|brioche|tikka|croissant|\bshake|b[eé]chamel|br[uû]l[eé]e|\blassi|gelato|quiche|panna ?cotta|latte|cappuc|souffl|caramel")
MEAT = ("red", "poultry", "pork")
NAMES = {"nuts": "אגוזים או בוטנים", "fish": "דגים", "seafood": "פירות ים", "cheese": "גבינה", "dairy": "מוצרי חלב", "gluten": "גלוטן", "egg": "ביצים", "soy": "סויה",
         "sesame": "שומשום או טחינה", "red": "בשר", "poultry": "עוף", "pork": "חזיר", "honey": "דבש", "kosher": "בשר וחלב ביחד"}
_PLANT = r"צמחי|טבעוני|vegan|veggie|vegetarian|beyond|impossible|plant.?based"  # "המבורגר צמחי" isn't meat; it may still hold egg or cheese

# What someone writes -> what it rules out on a menu, and the words it rules out in the bot's own menu, top-ups and ideas.
SAID = [
    (r"טבעונ|\bvegan", (*MEAT, "fish", "seafood", "dairy", "egg", "honey"),
     ("עוף", "ביצ", "יוגורט", "קוטג", "דבש", "סלמון", "טונה", "דג", "הודו", "חטיף חלבון", "מי גבינה")),
    (rf"צמחונ|vegetarian|{_W}בשר{_E}(?! אדום| בקר| חזיר)|(?<!red )\bmeat", MEAT, ("עוף", "הודו")),
    (r"צמחונ|vegetarian", ("fish", "seafood"), ("סלמון", "טונה", "דג")),
    (rf"לקטוז|{_W}חלב{_E}|חלבי(?:ם|ת)?{_E}|\bmilk|dairy|lactose", ("dairy",), ("יוגורט", "קוטג", "חטיף חלבון", "מי גבינה")),
    (r"גבינ|cheese", ("cheese",), ("קוטג",)),
    (rf"אגוז|בוטנ|בוטן|שקד|קשיו|פיסטוק|{_W}לוז{_E}|פקאן|\bnuts?\b|peanut|almond|cashew|pistachio|walnut|hazelnut|pecan", ("nuts",),
     ("אגוז", "בוטנ", "שקד", "חטיף חלבון", "גרנולה")),
    (r"גלוטן|צליאק|כרסת|חיטה|gluten|coeliac|celiac|wheat", ("gluten",), ("שיבולת", "לחם", "גרנולה")),
    (rf"{_W}ביצ|\beggs?\b", ("egg",), ("ביצ",)),
    (r"עוף|עופות|chicken|poultry", ("poultry",), ("עוף",)),
    (rf"{_W}דג(?:ים|י)?{_E}|\bfish\b", ("fish",), ("דג", "סלמון", "טונה")),
    (r"פירות ים|רכיכ|סרטנ|סרטן|שרימפ|חסילונ|קלמרי|צדפ|shellfish|seafood|shrimp|prawn", ("seafood",), ()),
    (r"חזיר|\bpork", ("pork",), ()),
    (rf"בשר אדום|{_W}בקר{_E}|red meat|\bbeef", ("red",), ()),
    (r"סויה|\bsoy", ("soy",), ("סויה",)),
    (r"טחינה|טחינ|שומשום|sesame|tahini", ("sesame",), ("טחינ",)),
    (r"כשר|kosher", ("pork", "seafood", "kosher"), ()),
    (r"אבוקדו|avocado", (), ("אבוקדו",)), (r"בננ|banana", (), ("בננ",)), (r"תמר", (), ("תמר",)), (r"תפוח(?!י אדמה)|\bapple", (), ("תפוח",)),
    (r"דבש|honey", ("honey",), ("דבש",)), (r"שיבולת|\boat", (), ("שיבולת",)), (r"אורז|\brice", (), ("אורז",)),
    (r"תפוחי אדמה|בטטה|potato", (), ("תפוחי אדמה", "בטטה")), (r"פירות יער|תותים|berries", (), ("פירות יער",)),
]
# The English names of single foods people ask to leave out in Hebrew.
ENGLISH = {"סלמון": "salmon", "טונה": "tuna", "אבוקדו": "avocado|guacamole|גוואקמולי", "פטרי": "mushroom|truffle|כמהין", "בצל": "onion", "כוסבר": "cilantro|coriander",
           "חציל": "eggplant|aubergine|באבא ?גנוש", "זית": "olive", "עגבני": "tomato", "שום": "garlic", "חריף": "spicy|hot sauce|צ'?ילי|סריראצ'?ה",
           "חרדל": "mustard", "תות": "strawberr", "קיווי": "kiwi", "אננס": "pineapple", "סלרי": "celery", "תירס": "corn", "קוקוס": "coconut", "גזר": "carrot"}
# Words of the questionnaire's answer that are not food.
_TALK = set("""אלרגי אלרגית אלרגיה אלרגיות רגיש רגישה רגישות רגישויות סבילות צליאק צמחוני צמחונית טבעוני טבעונית אוהב אוהבת אוכל אוכלת אוכלים שונא שונאת נמנע נמנעת
 מעדיף מעדיפה יכול יכולה רוצה צריך צריכה אסור מותר בלי ללא לא אין אני לי גם רק כל כלום הכל הכול דבר דברים מאוד קצת בכלל לגמרי אבל חוץ מלבד וכל של עם את זה זו כמו למשל סוג סוגי סוגים מיני
 מאכל מאכלים אוכל ארוחה ארוחות בבוקר בערב בלילה אחרי לפני יותר פחות מדי הרבה טעים טעם מוצרי מוצר כשר כשרות שומר שומרת חוצלארץ מסוגל מסוגלת ים אדום לבן טרי חי
 allergic allergy allergies intolerant intolerance sensitive vegetarian vegan kosher like love dont don't cant can't doesnt eats with without from that only very free food foods meals anything nothing""".split())


def clean(text: object) -> str:
    """One form for what a menu or a phone writes in several: geresh, hyphens, capitals."""
    return re.sub(r"[-־–—]", " ", re.sub(r"[׳’‘`´]", "'", str(text or ""))).lower()


def groups(text: object) -> set[str]:
    t = clean(text)
    out = {g for said, gs, _ in SAID for g in gs if re.search(said, t)}
    if re.search(r"(?<!לא )אוכל(?:ת|ים|ות)? (?:גם |רק |כן )?דגים|pescatarian|פסקטרי", t):  # "צמחונית, אוכלת דגים"
        out.discard("fish")
    if re.search(r"לא (?:שומר(?:ת|ים|ות)? )?(?:על )?כשר", t):
        out -= {"kosher"} | ({"pork", "seafood"} if not re.search(r"חזיר|פירות ים|שרימפ|pork|seafood", t) else set())
    return out


def home_words(text: object) -> list[str]:
    """The words to keep out of what the bot suggests by itself."""
    t, fish = clean(text), "fish" in groups(text)
    out: list[str] = []
    for said, _, words in SAID:
        if re.search(said, t):
            out += [w for w in words if w not in out and (fish or w not in ("דג", "סלמון", "טונה"))]
    return out


def foods(text: object) -> list[str]:
    """The foods named in free text, as stems to look for in a dish: "לא אוהבת כוסברה ולא תותים" -> כוסבר, תות."""
    out = []
    for w in re.findall(r"[א-ת']{3,}|[a-z']{4,}", clean(text)):
        forms = [w] + [w[n:] for n in (1, 2) if len(w) - n >= (3 if n == 1 and w[0] == "ו" else 4) and re.match(rf"[ולבמהכש]{{{n}}}", w)]  # ולתותים -> תותים
        if any(f in _TALK or f == "חלבון" for f in forms):
            continue
        for f in forms:
            f = re.sub(r"(?:ות|ים|ה|ies|es|s)$", "", f) if len(f) > 4 else f
            if len(f) >= 3 and f not in out:
                out.append(f)
    return out


def _named(word: str, text: str) -> bool:
    """The food itself is written in the text. A short word has to end there: דג is not דגנים, תות is תותים."""
    if not re.match("[א-ת]", word):
        return bool(re.search(r"\b" + re.escape(word), text))
    return bool(re.search(_W + re.escape(word) + (rf"(?:ים|ות|י|ה)?{_E}" if len(word) <= 3 else ""), text))


def why_not(avoids: set[str], words: list[str], dish: object) -> str:
    """What in the dish they avoid, in Hebrew, or empty. avoids: groups(); words: the single foods they asked to leave out."""
    t = clean(dish)
    for g in sorted(avoids - {"kosher"}):
        if g in MEAT and re.search(_PLANT, t) or g == "gluten" and re.search(r"(?:ללא|בלי|נטול) גלוטן|gluten.?free|\bgf\b", t):
            continue
        if re.search(MENU[g], t):
            return NAMES[g]
    if "kosher" in avoids and re.search(MENU["dairy"], t) and re.search(MENU["red"] + "|" + MENU["poultry"], t) and not re.search(_PLANT, t):
        return NAMES["kosher"]
    for w in map(clean, words):
        if _named(w, t):
            return w
        if any((w.startswith(stem) or stem.startswith(w)) and re.search(pattern, t) for stem, pattern in ENGLISH.items()):
            return w
    return ""
