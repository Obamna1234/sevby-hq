package io.github.obamna1234.sevby

import java.util.Locale

/** Every language SEVBY speaks, by its own name: Latin script A–Z, then the other scripts (same list as the desktop app). */
object Languages {
    data class Lang(val tag: String, val own: String, val english: String)

    val ALL = listOf(
        Lang("id", "Bahasa Indonesia", "Indonesian"),
        Lang("ms", "Bahasa Melayu", "Malay"),
        Lang("ca", "Català", "Catalan"),
        Lang("cs", "Čeština", "Czech"),
        Lang("da", "Dansk", "Danish"),
        Lang("de", "Deutsch", "German"),
        Lang("en", "English", "English"),
        Lang("es", "Español", "Spanish"),
        Lang("es-419", "Español (Latinoamérica)", "Spanish (Latin America)"),
        Lang("fil", "Filipino", "Filipino"),
        Lang("fr", "Français", "French"),
        Lang("hr", "Hrvatski", "Croatian"),
        Lang("it", "Italiano", "Italian"),
        Lang("hu", "Magyar", "Hungarian"),
        Lang("nl", "Nederlands", "Dutch"),
        Lang("nb", "Norsk", "Norwegian"),
        Lang("pl", "Polski", "Polish"),
        Lang("pt", "Português", "Portuguese"),
        Lang("pt-BR", "Português (Brasil)", "Portuguese (Brazil)"),
        Lang("ro", "Română", "Romanian"),
        Lang("sk", "Slovenčina", "Slovak"),
        Lang("fi", "Suomi", "Finnish"),
        Lang("sv", "Svenska", "Swedish"),
        Lang("vi", "Tiếng Việt", "Vietnamese"),
        Lang("tr", "Türkçe", "Turkish"),
        Lang("el", "Ελληνικά", "Greek"),
        Lang("bg", "Български", "Bulgarian"),
        Lang("ru", "Русский", "Russian"),
        Lang("sr", "Српски", "Serbian"),
        Lang("uk", "Українська", "Ukrainian"),
        Lang("he", "עברית", "Hebrew"),
        Lang("ar", "العربية", "Arabic"),
        Lang("fa", "فارسی", "Persian"),
        Lang("ur", "اردو", "Urdu"),
        Lang("hi", "हिन्दी", "Hindi"),
        Lang("bn", "বাংলা", "Bengali"),
        Lang("th", "ไทย", "Thai"),
        Lang("ko", "한국어", "Korean"),
        Lang("ja", "日本語", "Japanese"),
        Lang("zh-Hans", "简体中文", "Chinese (Simplified)"),
        Lang("zh-Hant", "繁體中文", "Chinese (Traditional)"),
    )

    /** Same language? ("pt-BR" vs "pt" differ; "en-US" and "en" are the same.) */
    fun same(a: String, b: String): Boolean {
        fun norm(t: String): String {
            val x = t.substringBefore(',').replace('_', '-').lowercase()
            return when {
                x.startsWith("zh") -> if ("hant" in x || "-tw" in x || "-hk" in x) "zh-hant" else "zh-hans"
                x.startsWith("pt-br") -> "pt-br"
                x.startsWith("es-419") || (x.startsWith("es-") && x != "es-es") -> "es-419"
                x == "iw" || x.startsWith("iw-") -> "he"
                x == "in" || x.startsWith("in-") -> "id"
                x == "tl" || x.startsWith("tl-") -> "fil"
                x.startsWith("no") || x.startsWith("nn") -> "nb"
                else -> x.substringBefore('-')
            }
        }
        return norm(a) == norm(b)
    }

    fun systemTag(): String = Locale.getDefault().toLanguageTag()
}
