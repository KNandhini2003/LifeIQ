package com.lifeiq.companion.collectors

object PrivacyFilters {
    // Only capture notifications from whitelisted payment, bank, food, and shopping apps.
    val WHITELISTED_NOTIFICATION_PACKAGES: Set<String> = setOf(
        "com.google.android.apps.nbu.paisa.user", // Google Pay
        "com.phonepe.app",                        // PhonePe
        "net.one97.paytm",                        // Paytm
        "in.org.npci.upiapp",                     // BHIM
        "in.swiggy.android",                      // Swiggy
        "com.application.zomato",                 // Zomato
        "com.grofers.customerapp",                // Blinkit
        "com.zeptoconsumerapp",                   // Zepto
        "in.amazon.mShop.android.shopping",       // Amazon India
        "com.flipkart.android",                   // Flipkart
        "com.snapwork.hdfc",                      // HDFC MobileBanking
        "com.csam.icici.bank.imobile",            // iMobile Pay
        "com.sbi.lotusintouch",                   // YONO SBI
    )

    private val OTP_OR_PROMO_KEYWORDS = listOf(
        "otp",
        "one time password",
        "verification code",
        "do not share",
        "valid for",
        "pre-approved loan",
        "apply now",
        "congratulations",
    )

    private val TRANSACTION_HINTS = listOf(
        "debited",
        "deducted",
        "credited",
        "sent",
        "paid",
        "spent",
        "withdrawn",
        "transferred",
        "received",
        "upi",
        "a/c",
        "acct",
        "rs.",
        "rs ",
        "inr",
        "₹",
        "order",
        "emi",
        "autopay",
    )

    fun isAllowedNotificationPackage(packageName: String): Boolean {
        return packageName in WHITELISTED_NOTIFICATION_PACKAGES
    }

    fun isOtpOrPromo(text: String): Boolean {
        val lowered = text.lowercase()
        return OTP_OR_PROMO_KEYWORDS.any { it in lowered }
    }

    fun shouldForwardMessage(text: String): Boolean {
        if (isOtpOrPromo(text)) {
            return false
        }
        val lowered = text.lowercase()
        return TRANSACTION_HINTS.any { it in lowered }
    }
}
