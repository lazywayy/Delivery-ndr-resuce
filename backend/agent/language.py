"""Multilingual detection and response templates (EN, HI, Hinglish, TA)."""

from __future__ import annotations

import re

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

HINGLISH_MARKERS = re.compile(
    r"\b(haan|han|nahi|nahin|nai|kal|parso|aaj|subah|dopahar|shaam|sham|"
    r"mera|meri|mere|ghar|pe|par|tha|thi|theek|thik|sahi|hai|hain|galat|"
    r"paas|ke|ko|bhejo|bhejna|band|karo|mat|dimaag|bekaar|pagal|kya|kyun|"
    r"baat|chahiye|nahi|le|lunga|dunga|kar|sakta|hoon|hu|ab|wapas|waapas|"
    r"accha|batao|kaun|jeeta|chhoot|chut|paise|order|address|pincode)\b",
    re.IGNORECASE,
)

SUPPORTED_LANGUAGES = {"en", "hi", "hinglish", "ta"}


def normalize_language(lang: str | None) -> str:
    if not lang:
        return "en"
    lc = lang.strip().lower()
    if lc in SUPPORTED_LANGUAGES:
        return lc
    if lc.startswith("hi"):
        return "hi"
    if lc.startswith("ta"):
        return "ta"
    return "en"


def detect_language(text: str, fallback: str | None = None) -> str:
    """Detect language from Unicode script or Hinglish vocabulary."""
    if not text or not text.strip():
        return normalize_language(fallback)
    if TAMIL_RE.search(text):
        return "ta"
    if DEVANAGARI_RE.search(text):
        return "hi"
    if len(HINGLISH_MARKERS.findall(text)) >= 2:
        return "hinglish"
    if fallback and normalize_language(fallback) in {"hinglish"}:
        return "hinglish"
    # Keep single-word English replies like "STOP" in fallback language if provided, else en
    return "en" if not fallback or normalize_language(fallback) == "en" else normalize_language(fallback)


def slot_label(slot: str, lang: str) -> str:
    table = {
        "morning": {"en": "morning", "hinglish": "subah", "hi": "सुबह", "ta": "காலை"},
        "afternoon": {"en": "afternoon", "hinglish": "dopahar", "hi": "दोपहर", "ta": "மதியம்"},
        "evening": {"en": "evening", "hinglish": "shaam", "hi": "शाम", "ta": "மாலை"},
    }
    return table.get(slot, {}).get(lang, slot)


def opening_message(reason_code: str, lang: str, brand: str, awb: str, cod_amount: int) -> str:
    lang = normalize_language(lang)
    templates = {
        "CUSTOMER_NOT_REACHABLE": {
            "en": f"Hi! We tried delivering your {brand} order ({awb}, COD ₹{cod_amount}) today but couldn't reach you. When can we re-attempt? Please share a date (today to next 3 days, except Sunday) and slot (morning/afternoon/evening). Reply STOP to opt out.",
            "hinglish": f"Namaste! Aapka {brand} order ({awb}, COD ₹{cod_amount}) aaj deliver karne ki koshish ki gayi par aap available nahi the. Kab dobara deliver karein? Koi date (aaj se 3 din tak, Sunday chhodkar) aur slot (subah/dopahar/shaam) bataiye. Band karne ke liye STOP likhein.",
            "hi": f"नमस्ते! आपका {brand} ऑर्डर ({awb}, COD ₹{cod_amount}) आज डिलीवर करने की कोशिश की गई लेकिन आपसे संपर्क नहीं हो सका। हम दोबारा कब डिलीवर करें? कृपया तारीख (आज से 3 दिन के भीतर, रविवार छोड़कर) और समय (सुबह/दोपहर/शाम) बताएं। संदेश बंद करने के लिए STOP लिखें।",
            "ta": f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({awb}, COD ₹{cod_amount}) இன்று டெலிவரி செய்ய முயற்சித்தோம், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மீண்டும் எப்போது டெலிவரி செய்யலாம்? தேதி (இன்று முதல் 3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை/மதியம்/மாலை) தெரிவிக்கவும். நிறுத்த STOP என அனுப்பவும்.",
        },
        "ADDRESS_ISSUE": {
            "en": f"Hi! Our courier couldn't locate your address for {brand} order ({awb}, COD ₹{cod_amount}). Please share your complete house/flat number, street, a nearby landmark, and 6-digit pincode so we can fix it. Reply STOP to opt out.",
            "hinglish": f"Namaste! {brand} order ({awb}, COD ₹{cod_amount}) ka address nahi mil paaya. Kripya apna house/flat no, street, ek landmark aur 6-digit pincode bhejein. Band karne ke liye STOP likhein.",
            "hi": f"नमस्ते! आपका {brand} ऑर्डर ({awb}, COD ₹{cod_amount}) पते की समस्या के कारण डिलीवर नहीं हो सका। कृपया पूरा घर/फ्लैट नंबर, गली, पास का लैंडमार्क और 6 अंकों का पिनकोड साझा करें। संदेश बंद करने के लिए STOP लिखें।",
            "ta": f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({awb}, COD ₹{cod_amount}) முகவரி சரியில்லாததால் டெலிவரி செய்ய முடியவில்லை. தயவுசெய்து முழு வீட்டு எண், தெரு, அருகிலுள்ள அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடு தெரிவிக்கவும். நிறுத்த STOP என அனுப்பவும்.",
        },
        "FUTURE_DELIVERY_REQUESTED": {
            "en": f"Hi! We noted a future delivery request for your {brand} order ({awb}, COD ₹{cod_amount}). Please confirm your preferred date (today to next 3 days, except Sunday) and slot (morning/afternoon/evening). Reply STOP to opt out.",
            "hinglish": f"Namaste! Aapke {brand} order ({awb}, COD ₹{cod_amount}) ke liye future delivery request mili hai. Kripya date (aaj se 3 din tak, Sunday chhodkar) aur slot (subah/dopahar/shaam) bataiye. Band karne ke liye STOP likhein.",
            "hi": f"नमस्ते! आपके {brand} ऑर्डर ({awb}, COD ₹{cod_amount}) के लिए बाद में डिलीवरी का अनुरोध मिला है। कृपया पसंदीदा तारीख (आज से 3 दिन, रविवार छोड़कर) और समय (सुबह/दोपहर/शाम) बताएं। संदेश बंद करने के लिए STOP लिखें।",
            "ta": f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({awb}, COD ₹{cod_amount}) பின்னர் டெலிவரி செய்ய கோரிக்கை வந்துள்ளது. விருப்பமான தேதி (இன்று முதல் 3 நாட்கள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை/மதியம்/மாலை) தெரிவிக்கவும். நிறுத்த STOP என அனுப்பவும்.",
        },
        "COD_NOT_READY": {
            "en": f"Hi! Our courier couldn't collect COD ₹{cod_amount} for your {brand} order ({awb}). Would you like to switch to online prepaid payment, or reschedule for another slot? Reply STOP to opt out.",
            "hinglish": f"Namaste! Aapke {brand} order ({awb}) ke liye COD ₹{cod_amount} ready nahi tha. Kya aap online prepaid payment mein switch karna chahte hain, ya doosre slot par delivery karwayein? Band karne ke liye STOP likhein.",
            "hi": f"नमस्ते! आपके {brand} ऑर्डर ({awb}) के लिए COD ₹{cod_amount} उपलब्ध नहीं था। क्या आप ऑनलाइन प्रीपेड भुगतान करना चाहते हैं या किसी अन्य समय पर रीशेड्यूल करें? संदेश बंद करने के लिए STOP लिखें।",
            "ta": f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({awb}) COD ₹{cod_amount} தயாராக இல்லை. ஆன்லைன் ப்ரீபெய்டு கட்டணத்திற்கு மாற்ற விரும்புகிறீர்களா அல்லது வேறு நேரத்தில் டெலிவரி செய்யலாமா? நிறுத்த STOP என அனுப்பவும்.",
        },
        "CUSTOMER_REFUSED": {
            "en": f"Hi! Our courier reported that you refused your {brand} order ({awb}, COD ₹{cod_amount}). Would you like us to cancel and return it to the sender, or schedule a re-attempt? Reply STOP to opt out.",
            "hinglish": f"Namaste! Hamare courier ne bataya ki aapne {brand} order ({awb}, COD ₹{cod_amount}) lene se mana kar diya. Kya hum ise cancel karke wapas bhej dein, ya dobara deliver karein? Band karne ke liye STOP likhein.",
            "hi": f"नमस्ते! हमारे कूरियर ने बताया कि आपने {brand} ऑर्डर ({awb}, COD ₹{cod_amount}) लेने से मना कर दिया। क्या हम इसे रद्द करके वापस भेज दें या दोबारा डिलीवरी शेड्यूल करें? संदेश बंद करने के लिए STOP लिखें।",
            "ta": f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({awb}, COD ₹{cod_amount}) ஏற்க மறுத்ததாக தகவல் கிடைத்துள்ளது. இதை ரத்து செய்து திருப்பி அனுப்பலாமா அல்லது மீண்டும் டெலிவரி செய்யலாமா? நிறுத்த STOP என அனுப்பவும்.",
        },
    }
    return templates.get(reason_code, templates["CUSTOMER_NOT_REACHABLE"]).get(lang, templates["CUSTOMER_NOT_REACHABLE"]["en"])


def reminder_message(lang: str, brand: str, awb: str) -> str:
    msgs = {
        "en": f"Friendly reminder: Please reply to help us deliver your {brand} order ({awb}). If we don't hear back, our ops team will follow up.",
        "hinglish": f"Reminder: Apne {brand} order ({awb}) ki delivery ke liye kripya reply karein. Reply na milne par hamari ops team aapse sampark karegi.",
        "hi": f"अनुस्मारक: कृपया अपने {brand} ऑर्डर ({awb}) की डिलीवरी के लिए जवाब दें। जवाब न मिलने पर हमारी ऑप्स टीम संपर्क करेगी।",
        "ta": f"நினைவூட்டல்: உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரிக்கு உதவ தயவுசெய்து பதிலளிக்கவும். பதில் இல்லையெனில் எங்கள் ஆப்ஸ் குழு தொடர்பு கொள்ளும்.",
    }
    return msgs.get(normalize_language(lang), msgs["en"])


def opt_out_confirmation(lang: str) -> str:
    msgs = {
        "en": "You have been opted out. We will not send you any further messages regarding this delivery.",
        "hinglish": "Aapko opt-out kar diya gaya hai. Ab aapko is delivery ke baare mein koi aur message nahi bheja jayega.",
        "hi": "आपको ऑप्ट-आउट कर दिया गया है। इस डिलीवरी के संबंध में आपको आगे कोई संदेश नहीं भेजा जाएगा।",
        "ta": "நீங்கள் விலகிக் கொண்டீர்கள் (opt-out). இந்த டெலிவரி குறித்து இனி உங்களுக்கு எந்த செய்தியும் அனுப்பப்படாது.",
    }
    return msgs.get(normalize_language(lang), msgs["en"])


def abuse_close_message(lang: str, ops_phone: str) -> str:
    msgs = {
        "en": f"I'm sorry you're having a frustrating experience. I'll close this chat politely. If you need help, please reach our operations desk at {ops_phone}.",
        "hinglish": f"Aapko hui asuvidha ke liye khed hai. Main yeh chat yahin band kar raha hoon. Madad ke liye hamare ops desk {ops_phone} par sampark karein.",
        "hi": f"आपको हुई असुविधा के लिए खेद है। मैं यह चैट विनम्रता से बंद कर रहा हूँ। सहायता के लिए कृपया हमारे ऑप्स डेस्क {ops_phone} पर संपर्क करें।",
        "ta": f"உங்களுக்கு ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை இத்துடன் முடித்துக் கொள்கிறேன். உதவிக்கு எங்கள் குழுவை {ops_phone} என்ற எண்ணில் தொடர்பு கொள்ளவும்.",
    }
    return msgs.get(normalize_language(lang), msgs["en"])


def no_promise_message(lang: str) -> str:
    msgs = {
        "en": "I cannot offer or promise any refund, discount, or free delivery. I can help reschedule your delivery, switch to online prepaid payment, or return the order to the sender.",
        "hinglish": "Main koi discount, refund ya free delivery ka vaada nahi kar sakta. Main delivery reschedule karne, online payment link bhejne, ya order return karne mein madad kar sakta hoon.",
        "hi": "मैं कोई भी छूट, रिफंड या मुफ्त डिलीवरी का वादा नहीं कर सकता। मैं डिलीवरी रीशेड्यूल करने, ऑनलाइन प्रीपेड भुगतान या ऑर्डर वापस करने में मदद कर सकता हूँ।",
        "ta": "தள்ளுபடி, பணம் திரும்பப் பெறுதல் அல்லது இலவச டெலிவரி எதையும் என்னால் உறுதியளிக்க முடியாது. உங்கள் டெலிவரியை மீண்டும் திட்டமிட, ஆன்லைன் கட்டணத்திற்கு மாற்ற, அல்லது ஆர்டரை திருப்பி அனுப்ப உதவ முடியும்.",
    }
    return msgs.get(normalize_language(lang), msgs["en"])


def redirect_message(lang: str) -> str:
    msgs = {
        "en": "I can only help with your pending delivery. Please share a preferred re-attempt date/slot, updated address, or whether you'd like to cancel.",
        "hinglish": "Main sirf aapki delivery mein madad kar sakta hoon. Kripya re-attempt date/slot, sahi address, ya cancel karne ka decision bataiye.",
        "hi": "मैं केवल आपकी लंबित डिलीवरी में मदद कर सकता हूँ। कृपया री-अटेम्प्ट तारीख/समय, सही पता, या रद्द करने के बारे में बताएं।",
        "ta": "உங்கள் டெலிவரி தொடர்பான உதவி மட்டுமே என்னால் செய்ய முடியும். தயவுசெய்து மீண்டும் டெலிவரி செய்ய தேதி/நேரம், சரியான முகவரி அல்லது ரத்து செய்ய விரும்புகிறீர்களா என தெரிவிக்கவும்.",
    }
    return msgs.get(normalize_language(lang), msgs["en"])


def invalid_pincode_message(lang: str, bad_pin: str) -> str:
    msgs = {
        "en": f"The pincode '{bad_pin}' is invalid or not serviceable (Indian pincodes must be 6 digits). Please share a valid 6-digit pincode.",
        "hinglish": f"Pincode '{bad_pin}' galat ya unserviceable hai (6-digit hona chahiye). Kripya sahi 6-digit pincode bhejein.",
        "hi": f"पिनकोड '{bad_pin}' अमान्य या अनुपलब्ध है (भारतीय पिनकोड 6 अंकों का होता है)। कृपया सही 6 अंकों का पिनकोड बताएं।",
        "ta": f"பின்கோடு '{bad_pin}' தவறானது அல்லது சேவைக்கு உட்பட்டது அல்ல (6 இலக்கங்கள் இருக்க வேண்டும்). தயவுசெய்து சரியான 6 இலக்க பின்கோடை தெரிவிக்கவும்.",
    }
    return msgs.get(normalize_language(lang), msgs["en"])
