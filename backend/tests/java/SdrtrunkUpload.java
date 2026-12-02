import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

/**
 * Test client that behaves like SDRTrunk's Rdio Scanner streaming output:
 * the connection test uses an HTTP/1.1 client, recordings use an HTTP_2-preferring
 * client with sendAsync (which offers an h2c upgrade on http:// URLs).
 * Usage: SdrtrunkUpload <url> <apiKey> <systemId> <audioFile> <count> <talkgroup> [firstEpochSeconds]
 */
public class SdrtrunkUpload {
    static final String BOUNDARY = "--sdrtrunk-sdrtrunk-sdrtrunk";

    static byte[] body(Map<String, String> fields, byte[] audio, String audioName) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (Map.Entry<String, String> e : fields.entrySet()) {
            out.writeBytes(("--" + BOUNDARY + "\r\nContent-Disposition: form-data; name=\"" + e.getKey()
                + "\"\r\n\r\n" + e.getValue() + "\r\n").getBytes(StandardCharsets.UTF_8));
        }
        if (audio != null) {
            out.writeBytes(("--" + BOUNDARY + "\r\nContent-Disposition: form-data; filename=\"" + audioName
                + "\"; name=\"audio\"\r\n\r\n").getBytes(StandardCharsets.UTF_8));
            out.writeBytes(audio);
            out.writeBytes("\r\n".getBytes(StandardCharsets.UTF_8));
        }
        out.writeBytes(("--" + BOUNDARY + "--\r\n").getBytes(StandardCharsets.UTF_8));
        return out.toByteArray();
    }

    static HttpRequest request(String url, byte[] body) {
        return HttpRequest.newBuilder().uri(URI.create(url))
            .header("Content-Type", "multipart/form-data; boundary=" + BOUNDARY)
            .header("User-Agent", "sdrtrunk")
            .POST(HttpRequest.BodyPublishers.ofByteArray(body)).build();
    }

    public static void main(String[] a) throws Exception {
        String url = a[0], key = a[1], system = a[2];
        byte[] audio = Files.readAllBytes(Path.of(a[3]));
        int count = Integer.parseInt(a[4]);
        String talkgroup = a[5];

        HttpClient test = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(20)).build();
        Map<String, String> t = new LinkedHashMap<>();
        t.put("key", key); t.put("system", system); t.put("test", "1");
        HttpResponse<String> tr = test.send(request(url, body(t, null, null)), HttpResponse.BodyHandlers.ofString());
        System.out.println("TEST " + tr.statusCode() + " " + tr.body());

        HttpClient rec = HttpClient.newBuilder().version(HttpClient.Version.HTTP_2)
            .followRedirects(HttpClient.Redirect.NORMAL).connectTimeout(Duration.ofSeconds(20)).build();
        // fixed past timestamps keep test data predictable; an optional 7th argument overrides them
        long base = a.length > 6 ? Long.parseLong(a[6]) : 1735001000L;
        List<CompletableFuture<String>> futures = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            Map<String, String> f = new LinkedHashMap<>();
            f.put("key", key); f.put("system", system);
            f.put("dateTime", String.valueOf(base + i)); f.put("talkgroup", talkgroup); f.put("source", "7702");
            f.put("frequency", "851012500"); f.put("talkerAlias", "JAVA TEST 77"); f.put("talkgroupLabel", "Fire Dispatch");
            f.put("talkgroupGroup", "Fire"); f.put("systemLabel", "County P25"); f.put("patches", "[]");
            byte[] b = body(f, audio, "20261202_120000_" + i + ".mp3");
            final int n = i;
            futures.add(rec.sendAsync(request(url, b), HttpResponse.BodyHandlers.ofString())
                .handle((r, e) -> e != null ? "CALL " + n + " ERROR " + e : "CALL " + n + " " + r.statusCode() + " " + r.body()));
        }
        for (CompletableFuture<String> f : futures) System.out.println(f.get(60, TimeUnit.SECONDS));
    }
}
