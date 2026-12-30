/** The languages of the V2 assistant, in the order of the rows below. The Hindi and Thai texts still need a fluent reader. */
export const LANGUAGES = ["en", "de", "fr", "it", "pt", "hi", "es", "th"] as const;
export type Language = (typeof LANGUAGES)[number];
type Row = readonly [string, string, string, string, string, string, string, string];

const rows = {
  duration: ["Duration", "Dauer", "Durée", "Durata", "Duração", "अवधि", "Duración", "ระยะเวลา"],
  budget: ["Your budget", "Dein Budget", "Ton budget", "Il tuo budget", "Seu orçamento", "आपका बजट", "Tu presupuesto", "งบประมาณของคุณ"],
  destination: ["Destination", "Reiseziel", "Destination", "Destinazione", "Destino", "गंतव्य", "Destino", "จุดหมาย"],
  travellers: ["Travellers", "Reisende", "Voyageurs", "Viaggiatori", "Viajantes", "यात्री", "Viajeros", "ผู้เดินทาง"],
  weather_now: ["Weather now", "Wetter jetzt", "Météo actuelle", "Meteo attuale", "Tempo agora", "अभी का मौसम", "Tiempo ahora", "อากาศตอนนี้"],
  humidity: ["Humidity", "Luftfeuchtigkeit", "Humidité", "Umidità", "Umidade", "नमी", "Humedad", "ความชื้น"],
  wind: ["Wind", "Wind", "Vent", "Vento", "Vento", "हवा", "Viento", "ลม"],
  rain: ["Chance of rain or snow", "Regen- oder Schneerisiko", "Risque de pluie ou de neige", "Probabilità di pioggia o neve", "Chance de chuva ou neve", "बारिश या बर्फ़ की संभावना", "Probabilidad de lluvia o nieve", "โอกาสฝนหรือหิมะ"],
  next_days: ["Next days", "Nächste Tage", "Prochains jours", "Prossimi giorni", "Próximos dias", "अगले दिन", "Próximos días", "วันถัดไป"],
  wear_cold: ["Pack a warm coat, a hat and gloves.", "Pack einen warmen Mantel, Mütze und Handschuhe ein.", "Prends un manteau chaud, un bonnet et des gants.", "Porta un cappotto caldo, berretto e guanti.", "Leve um casaco quente, gorro e luvas.", "गर्म कोट, टोपी और दस्ताने रखें।", "Lleva un abrigo cálido, gorro y guantes.", "เตรียมเสื้อโค้ตหนา หมวก และถุงมือ"],
  wear_cool: ["Pack a warm jacket.", "Pack eine warme Jacke ein.", "Prends une veste chaude.", "Porta una giacca calda.", "Leve uma jaqueta quente.", "गर्म जैकेट रखें।", "Lleva una chaqueta cálida.", "เตรียมแจ็กเก็ตกันหนาว"],
  wear_mild: ["Light layers are enough.", "Leichte Kleidung in Schichten reicht.", "Quelques couches légères suffisent.", "Bastano strati leggeri.", "Camadas leves bastam.", "हल्के कपड़ों की परतें काफ़ी हैं।", "Bastan capas ligeras.", "เสื้อผ้าบาง ๆ หลายชั้นก็พอ"],
  wear_hot: ["Pack light clothes and sun protection.", "Pack leichte Kleidung und Sonnenschutz ein.", "Prends des vêtements légers et une protection solaire.", "Porta vestiti leggeri e protezione solare.", "Leve roupas leves e proteção solar.", "हल्के कपड़े और धूप से बचाव का सामान रखें।", "Lleva ropa ligera y protección solar.", "เตรียมเสื้อผ้าบางเบาและของกันแดด"],
  wear_rain: ["Take rain protection.", "Nimm Regenschutz mit.", "Prévois une protection contre la pluie.", "Porta una protezione per la pioggia.", "Leve proteção para chuva.", "बारिश से बचाव का सामान रखें।", "Lleva protección para la lluvia.", "พกอุปกรณ์กันฝน"],
  itinerary: ["Your suggested itinerary", "Dein Reisevorschlag", "Ton itinéraire proposé", "Il tuo itinerario suggerito", "Seu roteiro sugerido", "आपका सुझाया गया कार्यक्रम", "Tu itinerario sugerido", "แผนการเดินทางที่แนะนำ"],
  day: ["Day {a}", "Tag {a}", "Jour {a}", "Giorno {a}", "Dia {a}", "दिन {a}", "Día {a}", "วันที่ {a}"],
  morning: ["Morning", "Vormittag", "Matin", "Mattina", "Manhã", "सुबह", "Mañana", "เช้า"],
  afternoon: ["Afternoon", "Nachmittag", "Après-midi", "Pomeriggio", "Tarde", "दोपहर", "Tarde", "บ่าย"],
  evening: ["Evening", "Abend", "Soir", "Sera", "Noite", "शाम", "Noche", "เย็น"],
  draft: ["Draft. Check places, times and prices before you book.", "Entwurf. Prüfe Orte, Zeiten und Preise, bevor du buchst.", "Brouillon. Vérifie les lieux, les horaires et les prix avant de réserver.", "Bozza. Controlla luoghi, orari e prezzi prima di prenotare.", "Rascunho. Confira lugares, horários e preços antes de reservar.", "मसौदा। बुकिंग से पहले जगह, समय और कीमत जाँचें।", "Borrador. Comprueba lugares, horarios y precios antes de reservar.", "ฉบับร่าง โปรดตรวจสอบสถานที่ เวลา และราคาก่อนจอง"],
  food: ["Food idea, not checked: {a}", "Essensidee, nicht geprüft: {a}", "Idée repas, non vérifiée : {a}", "Idea per mangiare, non verificata: {a}", "Ideia para comer, não verificada: {a}", "खाने का सुझाव, जाँचा नहीं गया: {a}", "Idea para comer, sin verificar: {a}", "ไอเดียอาหาร ยังไม่ได้ตรวจสอบ: {a}"],
  show_map: ["Show on the map", "Auf der Karte zeigen", "Voir sur la carte", "Mostra sulla mappa", "Ver no mapa", "नक्शे पर देखें", "Ver en el mapa", "ดูบนแผนที่"],
  budget_title: ["Budget planner", "Budgetplaner", "Planificateur de budget", "Pianifica il budget", "Planejador de orçamento", "बजट योजना", "Planificador de presupuesto", "วางแผนงบประมาณ"],
  budget_total: ["Total budget", "Gesamtbudget", "Budget total", "Budget totale", "Orçamento total", "कुल बजट", "Presupuesto total", "งบประมาณรวม"],
  budget_note: ["A suggested split of your money, not prices. The journey there is not included.", "Ein Vorschlag zur Aufteilung, keine Preise. Die Anreise ist nicht enthalten.", "Une répartition proposée, pas des prix. Le trajet pour s'y rendre n'est pas compris.", "Una suddivisione suggerita, non prezzi. Il viaggio di andata non è incluso.", "Uma divisão sugerida, não preços. A viagem até lá não está incluída.", "यह पैसे का सुझाया गया बँटवारा है, कीमतें नहीं। वहाँ पहुँचने का खर्च शामिल नहीं है।", "Un reparto sugerido, no precios. El viaje hasta allí no está incluido.", "เป็นการแบ่งงบที่แนะนำ ไม่ใช่ราคาจริง และไม่รวมค่าเดินทางไปที่นั่น"],
  stay: ["Accommodation", "Unterkunft", "Hébergement", "Alloggio", "Hospedagem", "ठहरना", "Alojamiento", "ที่พัก"],
  meals: ["Food and drinks", "Essen und Trinken", "Repas et boissons", "Cibo e bevande", "Comida e bebida", "खाना-पीना", "Comida y bebida", "อาหารและเครื่องดื่ม"],
  activities: ["Attractions", "Aktivitäten", "Activités", "Attività", "Atrações", "घूमना", "Actividades", "กิจกรรม"],
  transport: ["Local transport", "Verkehr vor Ort", "Transports sur place", "Trasporti locali", "Transporte local", "स्थानीय परिवहन", "Transporte local", "การเดินทางในพื้นที่"],
  reserve: ["Reserve", "Reserve", "Réserve", "Riserva", "Reserva", "बचत", "Reserva", "เงินสำรอง"],
  per_day: ["Per day", "Pro Tag", "Par jour", "Al giorno", "Por dia", "प्रति दिन", "Por día", "ต่อวัน"],
  price_found: ["Price found: {a}", "Gefundener Preis: {a}", "Prix trouvé : {a}", "Prezzo trovato: {a}", "Preço encontrado: {a}", "मिली हुई कीमत: {a}", "Precio encontrado: {a}", "ราคาที่พบ: {a}"],
  ask_budget: ["Plan again with {a}", "Mit {a} neu planen", "Replanifier avec {a}", "Pianifica di nuovo con {a}", "Planejar de novo com {a}", "{a} के साथ फिर से योजना बनाएँ", "Planificar de nuevo con {a}", "วางแผนใหม่ด้วยงบ {a}"],
  hotels: ["Hotels", "Hotels", "Hôtels", "Hotel", "Hotéis", "होटल", "Hoteles", "โรงแรม"],
  flights: ["Flights", "Flüge", "Vols", "Voli", "Voos", "उड़ानें", "Vuelos", "เที่ยวบิน"],
  events: ["Events", "Veranstaltungen", "Événements", "Eventi", "Eventos", "कार्यक्रम", "Eventos", "กิจกรรมและงานแสดง"],
  lowest: ["Lowest price here", "Niedrigster Preis hier", "Prix le plus bas ici", "Prezzo più basso qui", "Menor preço aqui", "यहाँ सबसे कम कीमत", "Precio más bajo aquí", "ราคาต่ำสุดในรายการนี้"],
  rating: ["Rating {a}", "Bewertung {a}", "Note {a}", "Valutazione {a}", "Avaliação {a}", "रेटिंग {a}", "Valoración {a}", "คะแนน {a}"],
  per_night: ["per night", "pro Nacht", "par nuit", "a notte", "por noite", "प्रति रात", "por noche", "ต่อคืน"],
  whole_stay: ["for the whole stay", "für den ganzen Aufenthalt", "pour tout le séjour", "per tutto il soggiorno", "pela estadia toda", "पूरे प्रवास के लिए", "por toda la estancia", "ตลอดการเข้าพัก"],
  no_price: ["Price not known", "Preis nicht bekannt", "Prix inconnu", "Prezzo non noto", "Preço não conhecido", "कीमत मालूम नहीं", "Precio desconocido", "ไม่ทราบราคา"],
  prices_change: ["Prices and free places can change. Check them with the provider.", "Preise und freie Plätze können sich ändern. Prüfe sie beim Anbieter.", "Les prix et disponibilités peuvent changer. Vérifie auprès du fournisseur.", "Prezzi e disponibilità possono cambiare. Controlla presso il fornitore.", "Preços e vagas podem mudar. Confira com o fornecedor.", "कीमतें और उपलब्धता बदल सकती हैं। प्रदाता से जाँच लें।", "Los precios y las plazas pueden cambiar. Compruébalo con el proveedor.", "ราคาและที่ว่างอาจเปลี่ยนแปลง โปรดตรวจสอบกับผู้ให้บริการ"],
  more_dates: ["and {a} more dates", "und {a} weitere Termine", "et {a} autres dates", "e altre {a} date", "e mais {a} datas", "और {a} तारीखें", "y {a} fechas más", "และอีก {a} วัน"],
  facts: ["Checked travel facts", "Geprüfte Reisefakten", "Informations vérifiées", "Informazioni verificate", "Informações verificadas", "जाँचे गए यात्रा तथ्य", "Datos de viaje verificados", "ข้อมูลการเดินทางที่ตรวจสอบแล้ว"],
  source: ["Source", "Quelle", "Source", "Fonte", "Fonte", "स्रोत", "Fuente", "แหล่งที่มา"],
  checked: ["checked {a}", "geprüft am {a}", "vérifié le {a}", "verificato il {a}", "verificado em {a}", "{a} को जाँचा गया", "comprobado el {a}", "ตรวจสอบเมื่อ {a}"],
  unchecked: ["What could not be checked ({a})", "Was nicht geprüft werden konnte ({a})", "Ce qui n'a pas pu être vérifié ({a})", "Cosa non è stato possibile verificare ({a})", "O que não pôde ser verificado ({a})", "क्या जाँचा नहीं जा सका ({a})", "Lo que no se pudo comprobar ({a})", "สิ่งที่ตรวจสอบไม่ได้ ({a})"],
  text: ["Text (shortened)", "Text (gekürzt)", "Texte (abrégé)", "Testo (abbreviato)", "Texto (resumido)", "पाठ (संक्षिप्त)", "Texto (abreviado)", "ข้อความ (ย่อ)"],
  photo: ["Photo", "Foto", "Photo", "Foto", "Foto", "फ़ोटो", "Foto", "ภาพถ่าย"],
  new_tab: ["opens in a new tab", "öffnet einen neuen Tab", "ouvre un nouvel onglet", "si apre in una nuova scheda", "abre em uma nova aba", "नए टैब में खुलता है", "se abre en una pestaña nueva", "เปิดในแท็บใหม่"],
} satisfies Record<string, Row>;

export type LabelKey = keyof typeof rows;
export const LABEL_KEYS = Object.keys(rows);

export type Words = {
  language: Language;
  say: (key: LabelKey, value?: string | number) => string;
  money: (amount: number, currency: string) => string;
  /** A calendar day such as 2027-01-14. */
  date: (day: string) => string;
  number: (value: number, unit: "day" | "celsius" | "percent" | "kilometer-per-hour") => string;
};

/** Texts, dates, amounts and units in one language. */
export function words(language: Language): Words {
  const column = LANGUAGES.indexOf(language);
  const locale = language === "en" ? "en-GB" : language;
  return {
    language,
    say: (key, value = "") => rows[key][column].replace("{a}", () => String(value)),
    money: (amount, currency) => new Intl.NumberFormat(locale, { style: "currency", currency, maximumFractionDigits: Number.isInteger(amount) ? 0 : 2 }).format(amount),
    date: (day) => new Intl.DateTimeFormat(locale, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).format(new Date(`${day}T00:00:00Z`)),
    number: (value, unit) => new Intl.NumberFormat(locale, { style: "unit", unit, unitDisplay: unit === "day" ? "long" : "short", maximumFractionDigits: 0 }).format(value),
  };
}
