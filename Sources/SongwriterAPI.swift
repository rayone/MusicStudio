import Foundation
public enum SongwriterAPIError: LocalizedError {
    case invalidURL
    case missingToken
    case invalidResponse
    case disabled
    case server(Int)

    public var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "Enter a valid Songwriter API URL."
        case .missingToken:
            return "Enter a Songwriter Bearer token."
        case .invalidResponse:
            return "Songwriter returned an invalid response."
        case .disabled:
            return "Songwriter API integration is disabled in Settings."
        case .server(let status):
            return "Songwriter request failed (HTTP \(status))."
        }
    }
}

public final class SongwriterAPI {
    public static let shared = SongwriterAPI()
    public static let defaultBaseURL = "http://127.0.0.1:8000"
    public static let defaultLocalToken = "musicstudio"

    private static let baseURLKey = "songwriterAPIBaseURL"
    private static let tokenKey = "songwriterAPIToken"
    private static let enabledKey = "songwriterAPIEnabled"

    private let session: URLSession

    private init() {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 8
        config.timeoutIntervalForResource = 15
        config.waitsForConnectivity = false
        session = URLSession(configuration: config)
    }

    public static var isEnabled: Bool {
        get {
            if UserDefaults.standard.object(forKey: enabledKey) == nil {
                return true
            }
            return UserDefaults.standard.bool(forKey: enabledKey)
        }
        set {
            UserDefaults.standard.set(newValue, forKey: enabledKey)
        }
    }

    public static var configuredBaseURL: String {
        UserDefaults.standard.string(forKey: baseURLKey) ?? defaultBaseURL
    }

    public static var configuredToken: String {
        UserDefaults.standard.string(forKey: tokenKey) ?? defaultLocalToken
    }

    public static func saveConfiguration(baseURL: String, token: String, isEnabled: Bool? = nil) throws {
        let normalized = try validatedBaseURL(baseURL)
            .absoluteString
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let cleanToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanToken.isEmpty else { throw SongwriterAPIError.missingToken }
        UserDefaults.standard.set(normalized, forKey: baseURLKey)
        UserDefaults.standard.set(cleanToken, forKey: tokenKey)
        if let isEnabled = isEnabled {
            self.isEnabled = isEnabled
        }
    }

    @discardableResult
    public func testConnection(baseURL: String, token: String) async throws -> Int {
        let root = try Self.validatedBaseURL(baseURL)
        let cleanToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanToken.isEmpty else { throw SongwriterAPIError.missingToken }
        let response: SongwriterSongList = try await get(
            "v1/songs",
            queryItems: [
                URLQueryItem(name: "status", value: "ready"),
                URLQueryItem(name: "limit", value: "1")
            ],
            baseURL: root,
            token: cleanToken,
            as: SongwriterSongList.self
        )
        return response.songs.count
    }

    public func songs(allRevisions: Bool = false) async throws -> [SongwriterSongSummary] {
        guard Self.isEnabled else { throw SongwriterAPIError.disabled }
        let root = try Self.validatedBaseURL(Self.configuredBaseURL)
        // Takes are grouped server-side via take_group; the old all_revisions flag is a
        // no-op and no longer sent.
        _ = allRevisions
        // Follow next_cursor until the server reports the last page. The server caps each
        // page at 100, so a large library takes several requests.
        var summaries: [SongwriterSongSummary] = []
        var seenCursors = Set<String>()
        var cursor: String?
        repeat {
            var query = [
                URLQueryItem(name: "status", value: "all"),
                URLQueryItem(name: "limit", value: "100")
            ]
            if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
            let page = try await get(
                "v1/songs",
                queryItems: query,
                baseURL: root,
                token: Self.configuredToken,
                as: SongwriterSongList.self
            )
            summaries.append(contentsOf: page.songs)
            cursor = page.songs.isEmpty ? nil : page.next_cursor
            if let next = cursor, !seenCursors.insert(next).inserted {
                throw SongwriterAPIError.invalidResponse   // a repeated cursor would loop forever
            }
        } while cursor != nil
        let missingIds = summaries.filter { $0.created_at == nil }.map(\.id)
        if !missingIds.isEmpty {
            let createdById = await withTaskGroup(of: (String, String?).self) { group in
                for id in missingIds {
                    group.addTask { [self] in
                        let detail = try? await get(
                            "v1/songs/\(id)",
                            baseURL: root,
                            token: Self.configuredToken,
                            as: SongwriterSongDetail.self
                        )
                        return (id, detail?.created_at)
                    }
                }
                var result: [String: String] = [:]
                for await (id, createdAt) in group {
                    if let createdAt { result[id] = createdAt }
                }
                return result
            }
            for index in summaries.indices {
                summaries[index].created_at = createdById[summaries[index].id]
            }
        }
        return summaries
    }

    public func song(id: String, revision: Int? = nil) async throws -> SongwriterSongDetail {
        guard Self.isEnabled else { throw SongwriterAPIError.disabled }
        let root = try Self.validatedBaseURL(Self.configuredBaseURL)
        var queryItems: [URLQueryItem] = []
        if let revision = revision {
            queryItems.append(URLQueryItem(name: "revision", value: String(revision)))
        }
        return try await get(
            "v1/songs/\(id)",
            queryItems: queryItems,
            baseURL: root,
            token: Self.configuredToken,
            as: SongwriterSongDetail.self
        )
    }

    func deleteSong(id: String) async throws {
        guard Self.isEnabled else { throw SongwriterAPIError.disabled }
        let root = try Self.validatedBaseURL(Self.configuredBaseURL)
        _ = try await send("api/crafted_songs/\(id)", method: "DELETE",
                           baseURL: root, token: Self.configuredToken)
    }

    private func get<T: Decodable>(
        _ path: String,
        queryItems: [URLQueryItem] = [],
        baseURL: URL,
        token: String,
        as type: T.Type
    ) async throws -> T {
        let data = try await send(path, method: "GET", queryItems: queryItems, baseURL: baseURL, token: token)
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw SongwriterAPIError.invalidResponse
        }
    }

    private func send(
        _ path: String,
        method: String,
        queryItems: [URLQueryItem] = [],
        baseURL: URL,
        token: String
    ) async throws -> Data {
        var components = URLComponents(
            url: baseURL.appendingPathComponent(path),
            resolvingAgainstBaseURL: false
        )
        components?.queryItems = queryItems.isEmpty ? nil : queryItems
        guard let url = components?.url else { throw SongwriterAPIError.invalidURL }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw SongwriterAPIError.invalidResponse
        }
        guard (200..<300).contains(http.statusCode) else {
            throw SongwriterAPIError.server(http.statusCode)
        }
        return data
    }

    private static func validatedBaseURL(_ value: String) throws -> URL {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              components.host != nil,
              components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil,
              let url = components.url,
              scheme == "http" || scheme == "https" else {
            throw SongwriterAPIError.invalidURL
        }
        return url
    }

}
