package moe.dfy.phone

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONObject
import java.util.UUID

data class Switches(
    val mic: Boolean = true, val sound: Boolean = false, val picture: Boolean = true,
    val voice: Boolean = true, val private: Boolean = false, val live: Boolean = false,
) {
    fun json() = JSONObject().put("mic", mic).put("sound", sound).put("picture", picture)
        .put("voice", voice).put("private", private).put("live", live)
}

data class Settings(
    val server: String = "", val token: String = "", val name: String = "手机", val home: Boolean = false,
    val switches: Switches = Switches(), val excluded: Set<String> = emptySet(),
    val frontCamera: Boolean = false, val powerSaving: Boolean = false,
)

class Preferences(context: Context) {
    private val prefs = context.getSharedPreferences("phone", Context.MODE_PRIVATE)
    val device: String = prefs.getString("device", null) ?: UUID.randomUUID().toString().also {
        prefs.edit().putString("device", it).apply()
    }

    fun read() = Settings(
        prefs.getString("server", "")!!, prefs.getString("token", "")!!, prefs.getString("name", "手机")!!,
        prefs.getBoolean("home", false),
        Switches(prefs.getBoolean("home", false) && prefs.getBoolean("mic", false), false,
            prefs.getBoolean("home", false) && prefs.getBoolean("picture", false), false,
            prefs.getBoolean("private", false), prefs.getBoolean("live", false)),
        prefs.getStringSet("excluded", emptySet())!!.toSet(),
        prefs.getBoolean("frontCamera", false), prefs.getBoolean("powerSaving", false),
    )

    fun save(value: Settings) {
        prefs.edit().putString("server", value.server).putString("token", value.token)
            .putString("name", value.name).putBoolean("home", value.home)
            .putBoolean("frontCamera", value.frontCamera).putBoolean("powerSaving", value.powerSaving)
            .putStringSet("excluded", value.excluded).apply()
        prefs.edit().apply {
            val switches = value.switches.json()
            switches.keys().forEach { putBoolean(it, switches.getBoolean(it)) }
        }.apply()
    }
}

// 仅保存未确认的投递；聊天历史始终向服务器要。
class PendingStore(context: Context) : SQLiteOpenHelper(context, "pending.db", null, 1) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE pending (id TEXT PRIMARY KEY, at REAL, header TEXT, audio BLOB, picture BLOB)")
    }
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    fun contains(id: String) = readableDatabase.rawQuery("SELECT 1 FROM pending WHERE id=?", arrayOf(id)).use { it.moveToFirst() }
    fun save(original: Packet) {
        val packet = original.withoutPicture()
        writableDatabase.insertWithOnConflict("pending", null, ContentValues().apply {
            put("id", packet.id); put("at", packet.at); put("header", packet.text)
            packet.media.forEachIndexed { index, bytes -> put(if (index == 0) "audio" else "picture", bytes) }
        }, SQLiteDatabase.CONFLICT_REPLACE)
    }
    fun remove(id: String) { writableDatabase.delete("pending", "id = ?", arrayOf(id)) }
    fun clear() { writableDatabase.delete("pending", null, null) }
    fun expire(before: Double): Int = writableDatabase.delete("pending", "at < ?", arrayOf(before.toString()))
    fun read(): List<Packet> = readableDatabase.rawQuery("SELECT id, at, header, audio, picture FROM pending ORDER BY at", null).use { rows ->
        buildList {
            while (rows.moveToNext()) add(Packet(rows.getString(0), rows.getDouble(1), rows.getString(2),
                buildList { for (index in 3..4) if (!rows.isNull(index)) add(rows.getBlob(index)) }))
        }
    }
}
