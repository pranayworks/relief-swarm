// Citizen page translations: English (source), Telugu, Hindi, Urdu (right-to-left).
// Keys are the English text on the page, so the HTML stays readable and any
// string without a translation simply stays in English.
const LANGS = { en: "English", te: "తెలుగు", hi: "हिन्दी", ur: "اردو" };
const RTL = new Set(["ur"]);
const T = {
  // ---- control-room dashboard chrome ----
  "Overview": { te: "అవలోకనం", hi: "अवलोकन", ur: "جائزہ" },
  "Inbox & chat": { te: "ఇన్‌బాక్స్ & చాట్", hi: "इनबॉक्स और चैट", ur: "ان باکس اور چیٹ" },
  "Weather & stats": { te: "వాతావరణం & గణాంకాలు", hi: "मौसम और आँकड़े", ur: "موسم اور اعداد و شمار" },
  "Operations": { te: "కార్యకలాపాలు", hi: "संचालन", ur: "آپریشنز" },
  "Shelters & public": { te: "ఆశ్రయాలు & ప్రజలు", hi: "आश्रय और जनता", ur: "پناہ گاہیں اور عوام" },
  "Fleet & supplies": { te: "వాహనాలు & సరఫరాలు", hi: "वाहन और आपूर्ति", ur: "گاڑیاں اور سامان" },
  "AI & activity": { te: "AI & కార్యకలాపం", hi: "AI और गतिविधि", ur: "AI اور سرگرمی" },
  "Open in a new tab": { te: "కొత్త ట్యాబ్‌లో తెరవండి", hi: "नए टैब में खोलें", ur: "نئے ٹیب میں کھولیں" },
  "Driver app": { te: "డ్రైవర్ యాప్", hi: "ड्राइवर ऐप", ur: "ڈرائیور ایپ" },
  "Citizen help page": { te: "పౌర సహాయ పేజీ", hi: "नागरिक सहायता पेज", ur: "شہری مدد صفحہ" },
  "How to use": { te: "ఎలా వాడాలి", hi: "कैसे इस्तेमाल करें", ur: "استعمال کا طریقہ" },
  "Shift report": { te: "షిఫ్ట్ నివేదిక", hi: "शिफ्ट रिपोर्ट", ur: "شفٹ رپورٹ" },
  "Report data (JSON)": { te: "నివేదిక డేటా (JSON)", hi: "रिपोर्ट डेटा (JSON)", ur: "رپورٹ ڈیٹا (JSON)" },
  "Dark mode": { te: "డార్క్ మోడ్", hi: "डार्क मोड", ur: "ڈارک موڈ" },
  "Light mode": { te: "లైట్ మోడ్", hi: "लाइट मोड", ur: "لائٹ موڈ" },
  "City": { te: "నగరం", hi: "शहर", ur: "شہر" },
  "Download report": { te: "నివేదిక డౌన్‌లోడ్", hi: "रिपोर्ट डाउनलोड करें", ur: "رپورٹ ڈاؤن لوڈ کریں" },
  "Notifications": { te: "నోటిఫికేషన్లు", hi: "सूचनाएँ", ur: "اطلاعات" },
  "Situation report": { te: "పరిస్థితి నివేదిక", hi: "स्थिति रिपोर्ट", ur: "صورتحال رپورٹ" },
  "Public alert": { te: "ప్రజా హెచ్చరిక", hi: "सार्वजनिक चेतावनी", ur: "عوامی الرٹ" },
  "Comms": { te: "సమాచారం", hi: "संचार", ur: "رابطہ" },
  "Collapse all": { te: "అన్నీ మూసివేయండి", hi: "सब बंद करें", ur: "سب بند کریں" },
  "Reset": { te: "రీసెట్", hi: "रीसेट", ur: "ری سیٹ" },
  "Incoming from the public": { te: "ప్రజల నుండి వచ్చినవి", hi: "जनता से आए अनुरोध", ur: "عوام کی طرف سے" },
  "Chat with people": { te: "ప్రజలతో చాట్", hi: "लोगों से चैट", ur: "لوگوں سے چیٹ" },
  "Live operations map": { te: "ప్రత్యక్ష కార్యకలాపాల మ్యాప్", hi: "लाइव संचालन मानचित्र", ur: "لائیو آپریشن نقشہ" },
  "Team comms": { te: "బృంద సమాచారం", hi: "टीम संचार", ur: "ٹیم رابطہ" },
  "Request supplies": { te: "సరఫరాలు కోరండి", hi: "आपूर्ति माँगें", ur: "سامان طلب کریں" },
  "Shelters": { te: "ఆశ్రయాలు", hi: "आश्रय स्थल", ur: "پناہ گاہیں" },
  "Volunteers": { te: "వాలంటీర్లు", hi: "स्वयंसेवक", ur: "رضاکار" },
  "Chat": { te: "చాట్", hi: "चैट", ur: "چیٹ" },
  "Chat with the control room": { te: "కంట్రోల్ రూమ్‌తో చాట్ చేయండి", hi: "नियंत्रण कक्ष से चैट करें", ur: "کنٹرول روم سے چیٹ کریں" },
  "Your name": { te: "మీ పేరు", hi: "आपका नाम", ur: "آپ کا نام" },
  "Your message": { te: "మీ సందేశం", hi: "आपका संदेश", ur: "آپ کا پیغام" },
  "Start chat": { te: "చాట్ ప్రారంభించండి", hi: "चैट शुरू करें", ur: "چیٹ شروع کریں" },
  "Send": { te: "పంపండి", hi: "भेजें", ur: "بھیجیں" },
  "Control room": { te: "కంట్రోల్ రూమ్", hi: "नियंत्रण कक्ष", ur: "کنٹرول روم" },
  "New reply from the control room.": { te: "కంట్రోల్ రూమ్ నుండి కొత్త సమాధానం.", hi: "नियंत्रण कक्ष से नया जवाब।", ur: "کنٹرول روم سے نیا جواب۔" },
  "Please write your name and a message.": { te: "దయచేసి మీ పేరు మరియు సందేశం రాయండి.", hi: "कृपया अपना नाम और संदेश लिखें।", ur: "براہ کرم اپنا نام اور پیغام لکھیں۔" },
  "Chat started. The control room will reply here.": { te: "చాట్ ప్రారంభమైంది. కంట్రోల్ రూమ్ ఇక్కడ సమాధానం ఇస్తుంది.", hi: "चैट शुरू हो गई। नियंत्रण कक्ष यहीं जवाब देगा।", ur: "چیٹ شروع ہو گئی۔ کنٹرول روم یہیں جواب دے گا۔" },
  "Type a message": { te: "సందేశం టైప్ చేయండి", hi: "संदेश लिखें", ur: "پیغام لکھیں" },
  "Flood help ·": { te: "వరద సహాయం ·", hi: "बाढ़ सहायता ·", ur: "سیلاب مدد ·" },
  "Emergency? Call": { te: "అత్యవసరమా? కాల్ చేయండి", hi: "आपातकाल? कॉल करें", ur: "ایمرجنسی؟ کال کریں" },
  "first.": { te: "ముందుగా.", hi: "पहले।", ur: "پہلے۔" },
  "I need help": { te: "నాకు సహాయం కావాలి", hi: "मुझे मदद चाहिए", ur: "مجھے مدد چاہیے" },
  "I'm safe": { te: "నేను సురక్షితం", hi: "मैं सुरक्षित हूँ", ur: "میں محفوظ ہوں" },

  "SMS alerts": { te: "SMS హెచ్చరికలు", hi: "SMS अलर्ट", ur: "SMS الرٹ" },
  "Missing people": { te: "తప్పిపోయిన వారు", hi: "लापता लोग", ur: "لاپتہ افراد" },
  "Volunteer": { te: "స్వచ్ఛంద సేవ", hi: "स्वयंसेवक", ur: "رضاکار" },
  "Send an SOS to the rescue control room": { te: "రెస్క్యూ కంట్రోల్ రూమ్‌కు SOS పంపండి", hi: "बचाव नियंत्रण कक्ष को SOS भेजें", ur: "ریسکیو کنٹرول روم کو SOS بھیجیں" },
  "112 Emergency": { te: "112 అత్యవసరం", hi: "112 आपातकाल", ur: "112 ایمرجنسی" },
  "108 Ambulance": { te: "108 అంబులెన్స్", hi: "108 एम्बुलेंस", ur: "108 ایمبولینس" },
  "101 Fire & rescue": { te: "101 అగ్నిమాపక & రెస్క్యూ", hi: "101 अग्निशमन और बचाव", ur: "101 فائر اور ریسکیو" },
  "1070 Disaster control room": { te: "1070 విపత్తు కంట్రోల్ రూమ్", hi: "1070 आपदा नियंत्रण कक्ष", ur: "1070 آفات کنٹرول روم" },
  "Use my location": { te: "నా లొకేషన్ వాడండి", hi: "मेरी लोकेशन लें", ur: "میرا مقام استعمال کریں" },
  "Or choose your area:": { te: "లేదా మీ ప్రాంతాన్ని ఎంచుకోండి:", hi: "या अपना इलाका चुनें:", ur: "یا اپنا علاقہ منتخب کریں:" },
  "Or choose your area": { te: "లేదా మీ ప్రాంతాన్ని ఎంచుకోండి", hi: "या अपना इलाका चुनें", ur: "یا اپنا علاقہ منتخب کریں" },
  "How many people need help?": { te: "ఎంత మందికి సహాయం కావాలి?", hi: "कितने लोगों को मदद चाहिए?", ur: "کتنے لوگوں کو مدد چاہیے؟" },
  "What do you need? Tick all that apply": { te: "మీకు ఏమి కావాలి? అన్నీ టిక్ చేయండి", hi: "आपको क्या चाहिए? सभी पर टिक करें", ur: "آپ کو کیا چاہیے؟ سب پر نشان لگائیں" },
  "Drinking water": { te: "తాగునీరు", hi: "पीने का पानी", ur: "پینے کا پانی" },
  "Food": { te: "ఆహారం", hi: "भोजन", ur: "کھانا" },
  "Regular medicines": { te: "రోజువారీ మందులు", hi: "नियमित दवाइयाँ", ur: "روزانہ کی دوائیں" },
  "Insulin / cold-chain medicine": { te: "ఇన్సులిన్ / చల్లగా ఉంచాల్సిన మందులు", hi: "इंसुलिन / ठंडी रखी जाने वाली दवा", ur: "انسولین / ٹھنڈی رکھی جانے والی دوا" },
  "Baby food & milk": { te: "పిల్లల ఆహారం & పాలు", hi: "शिशु आहार और दूध", ur: "بچوں کی غذا اور دودھ" },
  "Sanitary pads & hygiene kits": { te: "శానిటరీ ప్యాడ్లు & పరిశుభ్రత కిట్లు", hi: "सैनिटरी पैड और स्वच्छता किट", ur: "سینیٹری پیڈ اور صفائی کٹ" },
  "Dry clothes & blankets": { te: "పొడి బట్టలు & దుప్పట్లు", hi: "सूखे कपड़े और कंबल", ur: "خشک کپڑے اور کمبل" },
  "Elderly or disabled person needs evacuation": { te: "వృద్ధులు/వికలాంగులను తరలించాలి", hi: "बुज़ुर्ग या दिव्यांग को निकालना है", ur: "بزرگ یا معذور کو نکالنا ہے" },
  "Pregnant woman needs care": { te: "గర్భిణీకి వైద్య సహాయం", hi: "गर्भवती महिला को देखभाल चाहिए", ur: "حاملہ خاتون کو دیکھ بھال چاہیے" },
  "Injured person": { te: "గాయపడిన వ్యక్తి", hi: "घायल व्यक्ति", ur: "زخمی شخص" },
  "Pets or livestock stranded": { te: "పెంపుడు జంతువులు / పశువులు చిక్కుకున్నాయి", hi: "पालतू या मवेशी फँसे हैं", ur: "پالتو جانور یا مویشی پھنسے ہیں" },
  "Phone charging / power bank": { te: "ఫోన్ ఛార్జింగ్ / పవర్ బ్యాంక్", hi: "फ़ोन चार्जिंग / पावर बैंक", ur: "فون چارجنگ / پاور بینک" },
  "What's happening? (any language)": { te: "ఏం జరుగుతోంది? (ఏ భాషలోనైనా)", hi: "क्या हो रहा है? (किसी भी भाषा में)", ur: "کیا ہو رہا ہے؟ (کسی بھی زبان میں)" },
  "Photo (optional)": { te: "ఫోటో (ఐచ్ఛికం)", hi: "फ़ोटो (वैकल्पिक)", ur: "تصویر (اختیاری)" },
  "Send SOS": { te: "SOS పంపండి", hi: "SOS भेजें", ur: "SOS بھیجیں" },
  "No internet.": { te: "ఇంటర్నెట్ లేదు.", hi: "इंटरनेट नहीं है।", ur: "انٹرنیٹ نہیں ہے۔" },
  "Your SOS is saved on this phone and will send by itself as soon as any signal returns.": {
    te: "మీ SOS ఈ ఫోన్‌లో సేవ్ అయింది, సిగ్నల్ రాగానే దానంతట అదే వెళ్తుంది.",
    hi: "आपका SOS इस फ़ोन में सेव है और सिग्नल आते ही अपने आप भेज दिया जाएगा।",
    ur: "آپ کا SOS اس فون میں محفوظ ہے اور سگنل آتے ہی خود بھیج دیا جائے گا۔" },
  "Send now by text message": { te: "ఇప్పుడే SMS ద్వారా పంపండి", hi: "अभी SMS से भेजें", ur: "ابھی SMS سے بھیجیں" },
  "Tell responders you're safe": { te: "మీరు సురక్షితంగా ఉన్నారని తెలపండి", hi: "बचाव दल को बताएँ कि आप सुरक्षित हैं", ur: "امدادی ٹیم کو بتائیں کہ آپ محفوظ ہیں" },
  "This helps rescuers focus on people who still need help.": { te: "దీంతో సహాయం అవసరమైన వారిపై రెస్క్యూ దృష్టి పెడుతుంది.", hi: "इससे बचाव दल ज़रूरतमंद लोगों पर ध्यान दे पाते हैं।", ur: "اس سے امدادی ٹیم ضرورت مندوں پر توجہ دے سکتی ہے۔" },
  "People with you who are safe": { te: "మీతో సురక్షితంగా ఉన్నవారు", hi: "आपके साथ सुरक्षित लोग", ur: "آپ کے ساتھ محفوظ لوگ" },
  "We are safe": { te: "మేము సురక్షితం", hi: "हम सुरक्षित हैं", ur: "ہم محفوظ ہیں" },
  "Nearest relief shelters": { te: "దగ్గరలోని సహాయ శిబిరాలు", hi: "नज़दीकी राहत शिविर", ur: "قریبی امدادی کیمپ" },
  "Sort by distance from me": { te: "నాకు దగ్గరగా ఉన్నవి ముందు", hi: "मेरी दूरी के हिसाब से", ur: "میرے فاصلے کے لحاظ سے" },
  "Get flood alerts by SMS": { te: "SMS ద్వారా వరద హెచ్చరికలు పొందండి", hi: "SMS से बाढ़ अलर्ट पाएँ", ur: "SMS پر سیلاب الرٹ حاصل کریں" },
  "Mobile number": { te: "మొబైల్ నంబర్", hi: "मोबाइल नंबर", ur: "موبائل نمبر" },
  "Your area": { te: "మీ ప్రాంతం", hi: "आपका इलाका", ur: "آپ کا علاقہ" },
  "Language": { te: "భాష", hi: "भाषा", ur: "زبان" },
  "I agree to receive flood alert SMS.": { te: "వరద హెచ్చరిక SMS పొందడానికి అంగీకరిస్తున్నాను.", hi: "मैं बाढ़ अलर्ट SMS पाने के लिए सहमत हूँ।", ur: "میں سیلاب الرٹ SMS لینے پر راضی ہوں۔" },
  "Sign me up": { te: "నమోదు చేయండి", hi: "मुझे जोड़ें", ur: "مجھے شامل کریں" },
  "Unsubscribe": { te: "ఆపివేయండి", hi: "बंद करें", ur: "بند کریں" },
  "Find or report a missing person": { te: "తప్పిపోయిన వ్యక్తిని వెతకండి లేదా నివేదించండి", hi: "लापता व्यक्ति खोजें या रिपोर्ट करें", ur: "لاپتہ شخص تلاش کریں یا رپورٹ کریں" },
  "Search": { te: "వెతకండి", hi: "खोजें", ur: "تلاش" },
  "Report a missing person": { te: "తప్పిపోయిన వ్యక్తిని నివేదించండి", hi: "लापता व्यक्ति की रिपोर्ट करें", ur: "لاپتہ شخص کی رپورٹ کریں" },
  "Full name": { te: "పూర్తి పేరు", hi: "पूरा नाम", ur: "پورا نام" },
  "Age": { te: "వయస్సు", hi: "उम्र", ur: "عمر" },
  "Last seen area": { te: "చివరిగా కనిపించిన ప్రాంతం", hi: "आख़िरी बार देखा गया इलाका", ur: "آخری بار دیکھا گیا علاقہ" },
  "Description (clothes, features)": { te: "వివరణ (బట్టలు, గుర్తులు)", hi: "विवरण (कपड़े, पहचान)", ur: "تفصیل (کپڑے، پہچان)" },
  "Your phone (only rescuers see it, masked)": { te: "మీ ఫోన్ (రెస్క్యూ వారికి మాత్రమే)", hi: "आपका फ़ोन (केवल बचाव दल को दिखेगा)", ur: "آپ کا فون (صرف امدادی ٹیم دیکھے گی)" },
  "Report missing person": { te: "నివేదించండి", hi: "रिपोर्ट करें", ur: "رپورٹ کریں" },
  "Missing": { te: "తప్పిపోయారు", hi: "लापता", ur: "لاپتہ" },
  "Found": { te: "దొరికారు", hi: "मिल गए", ur: "مل گئے" },
  "Volunteer to help": { te: "స్వచ్ఛందంగా సహాయం చేయండి", hi: "स्वयंसेवक बनें", ur: "رضاکار بنیں" },
  "The control room calls nearby volunteers when boats, drivers or medical help are needed.": {
    te: "పడవలు, డ్రైవర్లు లేదా వైద్య సహాయం అవసరమైనప్పుడు కంట్రోల్ రూమ్ దగ్గరలోని వాలంటీర్లను పిలుస్తుంది.",
    hi: "नाव, ड्राइवर या चिकित्सा मदद की ज़रूरत पर नियंत्रण कक्ष नज़दीकी स्वयंसेवकों को बुलाता है।",
    ur: "کشتی، ڈرائیور یا طبی مدد کی ضرورت پر کنٹرول روم قریبی رضاکاروں کو بلاتا ہے۔" },
  "Name": { te: "పేరు", hi: "नाम", ur: "نام" },
  "What can you offer?": { te: "మీరు ఏమి అందించగలరు?", hi: "आप क्या मदद कर सकते हैं?", ur: "آپ کیا مدد کر سکتے ہیں؟" },
  "Has a boat": { te: "పడవ ఉంది", hi: "नाव है", ur: "کشتی ہے" },
  "Strong swimmer": { te: "బాగా ఈదగలను", hi: "अच्छा तैराक", ur: "اچھا تیراک" },
  "Tractor / high vehicle": { te: "ట్రాక్టర్ / ఎత్తైన వాహనం", hi: "ट्रैक्टर / ऊँचा वाहन", ur: "ٹریکٹر / اونچی گاڑی" },
  "Driver with vehicle": { te: "వాహనంతో డ్రైవర్", hi: "वाहन के साथ ड्राइवर", ur: "گاڑی کے ساتھ ڈرائیور" },
  "Doctor / nurse / first aid": { te: "డాక్టర్ / నర్సు / ప్రథమ చికిత్స", hi: "डॉक्टर / नर्स / प्राथमिक उपचार", ur: "ڈاکٹر / نرس / ابتدائی طبی امداد" },
  "Community kitchen": { te: "సామూహిక వంటశాల", hi: "सामुदायिक रसोई", ur: "کمیونٹی کچن" },
  "Electrician": { te: "ఎలక్ట్రీషియన్", hi: "इलेक्ट्रीशियन", ur: "الیکٹریشن" },
  "Translator": { te: "అనువాదకుడు", hi: "अनुवादक", ur: "مترجم" },
  "Anything else? (optional)": { te: "ఇంకేమైనా? (ఐచ్ఛికం)", hi: "और कुछ? (वैकल्पिक)", ur: "کچھ اور؟ (اختیاری)" },
  "Sign up as volunteer": { te: "వాలంటీర్‌గా నమోదు చేయండి", hi: "स्वयंसेवक के रूप में जुड़ें", ur: "رضاکار کے طور پر شامل ہوں" },
  "Your details are used only for flood response and are never shown publicly.": {
    te: "మీ వివరాలు వరద సహాయానికి మాత్రమే, ఎప్పుడూ బహిరంగంగా చూపబడవు.",
    hi: "आपकी जानकारी केवल बाढ़ राहत के लिए है और कभी सार्वजनिक नहीं होती।",
    ur: "آپ کی معلومات صرف سیلاب امداد کے لیے ہیں اور کبھی عام نہیں کی جاتیں۔" },
  "Search by name": { te: "పేరుతో వెతకండి", hi: "नाम से खोजें", ur: "نام سے تلاش کریں" },
  "No one found with that name.": { te: "ఆ పేరుతో ఎవరూ లేరు.", hi: "इस नाम से कोई नहीं मिला।", ur: "اس نام سے کوئی نہیں ملا۔" },
  "No missing-person reports yet.": { te: "ఇంకా నివేదికలు లేవు.", hi: "अभी कोई रिपोर्ट नहीं।", ur: "ابھی کوئی رپورٹ نہیں۔" },
  "Reported": { te: "నివేదించబడింది", hi: "रिपोर्ट हो गई", ur: "رپورٹ ہو گئی" },
  "All rescue teams have been told to look out.": { te: "అన్ని రెస్క్యూ బృందాలకు తెలియజేశాం.", hi: "सभी बचाव दलों को सूचित कर दिया गया है।", ur: "تمام امدادی ٹیموں کو اطلاع دے دی گئی ہے۔" },
  "Thank you! You're registered as a volunteer in": { te: "ధన్యవాదాలు! మీరు వాలంటీర్‌గా నమోదయ్యారు:", hi: "धन्यवाद! आप स्वयंसेवक के रूप में दर्ज हैं:", ur: "شکریہ! آپ رضاکار کے طور پر درج ہیں:" },
  "The control room may call you.": { te: "కంట్రోల్ రూమ్ మీకు కాల్ చేయవచ్చు.", hi: "नियंत्रण कक्ष आपको कॉल कर सकता है।", ur: "کنٹرول روم آپ کو کال کر سکتا ہے۔" },
  "Tick at least one way you can help.": { te: "కనీసం ఒకటి టిక్ చేయండి.", hi: "कम से कम एक विकल्प चुनें।", ur: "کم از کم ایک چیز چنیں۔" },
  "Please enter the person's name.": { te: "దయచేసి పేరు నమోదు చేయండి.", hi: "कृपया नाम लिखें।", ur: "براہ کرم نام لکھیں۔" },
  "Couldn't load areas. Check your connection.": { te: "ప్రాంతాలు లోడ్ కాలేదు. కనెక్షన్ చూడండి.", hi: "इलाके लोड नहीं हुए। कनेक्शन जाँचें।", ur: "علاقے لوڈ نہیں ہوئے۔ کنکشن چیک کریں۔" },
};

let currentLang = "en";
const originals = new WeakMap();

function t(text) { return (currentLang !== "en" && T[text]?.[currentLang]) || text; }

function applyLanguage(lang) {
  currentLang = LANGS[lang] ? lang : "en";
  document.documentElement.lang = currentLang;
  document.documentElement.dir = RTL.has(currentLang) ? "rtl" : "ltr";
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.parentElement?.closest("select, script, style, #msg, #missing-list, #shelter-list, #chat-log, .feed, .data-table tbody, .incoming-list, .community-list, .event-log")) continue;
    if (!originals.has(node)) originals.set(node, node.nodeValue);
    const source = originals.get(node);
    const key = source.trim();
    if (!key || !T[key]) continue;
    node.nodeValue = source.replace(key, t(key));
  }
  for (const input of document.querySelectorAll("[placeholder]")) {
    if (!input.dataset.ph) input.dataset.ph = input.placeholder;
    input.placeholder = t(input.dataset.ph);
  }
  try { localStorage.setItem("reliefswarm.lang", currentLang); } catch { /* private mode */ }
}
