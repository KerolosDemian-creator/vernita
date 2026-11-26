package com.example.vernita

import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

class MainActivity : FlutterActivity() {
    private val frameExecutor = Executors.newSingleThreadExecutor()

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cv/frame")
            .setMethodCallHandler { call, result ->
                if (call.method != "yuvToJpeg") {
                    result.notImplemented()
                    return@setMethodCallHandler
                }

                val width = call.argument<Int>("width")
                val height = call.argument<Int>("height")
                val y = call.argument<ByteArray>("y")
                val u = call.argument<ByteArray>("u")
                val v = call.argument<ByteArray>("v")
                val yStride = call.argument<Int>("yStride") ?: 0
                val uStride = call.argument<Int>("uStride") ?: 0
                val vStride = call.argument<Int>("vStride") ?: 0
                val yPixelStride = call.argument<Int>("yPixelStride") ?: 1
                val uPixelStride = call.argument<Int>("uPixelStride") ?: 1
                val vPixelStride = call.argument<Int>("vPixelStride") ?: 1
                val quality = call.argument<Int>("quality") ?: 65

                if (width == null || height == null || y == null || u == null || v == null) {
                    result.error("bad_args", "Missing image planes", null)
                    return@setMethodCallHandler
                }

                frameExecutor.execute {
                    try {
                        val nv21 = yuv420ToNv21(
                            width, height, y, u, v,
                            yStride, uStride, vStride,
                            yPixelStride, uPixelStride, vPixelStride
                        )
                        val out = ByteArrayOutputStream()
                        val yuv = YuvImage(nv21, ImageFormat.NV21, width, height, null)
                        yuv.compressToJpeg(Rect(0, 0, width, height), quality, out)
                        val jpeg = out.toByteArray()
                        runOnUiThread { result.success(jpeg) }
                    } catch (error: Exception) {
                        runOnUiThread {
                            result.error("encode_failed", error.message, null)
                        }
                    }
                }
            }
    }

    private fun yuv420ToNv21(
        width: Int,
        height: Int,
        y: ByteArray,
        u: ByteArray,
        v: ByteArray,
        yStride: Int,
        uStride: Int,
        vStride: Int,
        yPixelStride: Int,
        uPixelStride: Int,
        vPixelStride: Int
    ): ByteArray {
        val frameSize = width * height
        val nv21 = ByteArray(frameSize + frameSize / 2)
        var pos = 0

        for (row in 0 until height) {
            var src = row * yStride
            for (col in 0 until width) {
                nv21[pos++] = y[src]
                src += yPixelStride
            }
        }

        for (row in 0 until height / 2) {
            val uRow = row * uStride
            val vRow = row * vStride
            for (col in 0 until width / 2) {
                val uIndex = uRow + col * uPixelStride
                val vIndex = vRow + col * vPixelStride
                nv21[pos++] = if (vIndex < v.size) v[vIndex] else 0
                nv21[pos++] = if (uIndex < u.size) u[uIndex] else 0
            }
        }
        return nv21
    }

    override fun onDestroy() {
        frameExecutor.shutdown()
        super.onDestroy()
    }
}
