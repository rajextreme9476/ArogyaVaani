package com.quantambrains.arogyavaani.audio

/** G.711 mu-law codec: 8 kHz x 8 bit = 64 kbps, a quarter of 16 kHz PCM16. Matches backend/app/audio.py. */
object MuLaw {
    private const val BIAS = 0x84
    private const val CLIP = 32635

    private val DECODE_TABLE = ShortArray(256) { decodeByte(it) }

    private fun decodeByte(b: Int): Short {
        val u = b.inv() and 0xFF
        val sign = u and 0x80
        val exponent = (u shr 4) and 0x07
        val mantissa = u and 0x0F
        val x = (((mantissa shl 3) + BIAS) shl exponent) - BIAS
        return (if (sign != 0) -x else x).toShort()
    }

    fun encode(sample: Short): Byte {
        var x = sample.toInt()
        val sign = if (x < 0) 0x80 else 0
        if (x < 0) x = -x
        if (x > CLIP) x = CLIP
        x += BIAS
        var exponent = 7
        var mask = 0x4000
        while (exponent > 0 && (x and mask) == 0) {
            exponent--
            mask = mask shr 1
        }
        val mantissa = (x shr (exponent + 3)) and 0x0F
        return ((sign or (exponent shl 4) or mantissa).inv() and 0xFF).toByte()
    }

    fun decode(data: ByteArray): ShortArray = ShortArray(data.size) { DECODE_TABLE[data[it].toInt() and 0xFF] }
}
