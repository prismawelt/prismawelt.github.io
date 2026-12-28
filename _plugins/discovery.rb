# Search metadata is generated separately from the visible article content.
require "cgi"
require "json"
require "kramdown"
require "kramdown-parser-gfm"
require "open3"
require "time"

module Prismawelt
  module HeadingLinks
    # Read Kramdown's rendered anchors, including its suffixes for duplicate headings.
    def linked_headings(html, max_level = 2)
      headings = []
      collect_headings(Kramdown::Document.new(html, input: "html").root, headings, max_level)
      headings
    end

    def markdown_link_label(title)
      title.gsub(/[\\\[\]]/) { |character| "\\#{character}" }
    end

    private

    def collect_headings(node, headings, max_level)
      if node.type == :header && node.options[:level].between?(2, max_level) && node.attr["id"]
        title = CGI.unescapeHTML(node.options.fetch(:raw_text))
        headings << { "title" => title, "id" => node.attr.fetch("id"), "level" => node.options.fetch(:level) }
      end
      node.children.each { |child| collect_headings(child, headings, max_level) }
    end
  end

  class Discovery < Jekyll::Generator
    safe true
    priority :low

    def generate(site)
      @site = site
      @base = site.config.fetch("url").sub(%r{/$}, "") + site.config.fetch("baseurl", "")
      @descriptions = site.data.fetch("descriptions", {})
      pages = site.pages.select { |page| %w[ko en ja].include?(page.data["lang"]) }
      @pages_by_url = pages.to_h { |page| [page.url, page] }
      @articles = pages.select { |page| page.data["article"] }.group_by do |page|
        [page.data["lang"], page.data["section"]]
      end
      pages.each { |page| decorate(page) }
      # A feed changes when a source article is added, revised, moved or removed.
      archives = pages.select { |page| page.data["layout"] == "archive" }
      site.config["feed_updated"] = archives.group_by { |page| page.data["lang"] }.transform_values do |list|
        list.filter_map { |page| page.data["last_modified_at"] }.max_by { |stamp| Time.iso8601(stamp) }
      end
    end

    def absolute(path)
      @base + path
    end

    def last_modified(page)
      relative = page.path.sub(%r{\A#{Regexp.escape(@site.source)}/}, "")
      # Archive rows and search text are built from the sources in the section directory.
      relative = File.dirname(relative) if page.data["layout"] == "archive"
      output, status = Open3.capture2("git", "log", "-1", "--format=%cI", "--", relative,
                                     chdir: @site.source, err: File::NULL)
      status.success? && !output.strip.empty? ? Time.iso8601(output.strip).iso8601 : nil
    rescue Errno::ENOENT, ArgumentError
      nil
    end

    # Derive image URLs from the same Markdown that supplies the visible figures.
    def article_images(markdown)
      images = []
      visit = lambda do |node|
        if node.type == :img && node.attr["src"].to_s.start_with?("/assets/")
          images << node.attr
        end
        node.children.each { |child| visit.call(child) }
      end
      visit.call(markdown.root)
      images.uniq { |image| image["src"] }
    end

    def article_excerpt(markdown)
      # Skip embedded video URLs and translation notices when no summary was supplied.
      markdown.to_html.scan(%r{<p(?: [^>]*)?>(.*?)</p>}m).each do |(paragraph)|
        next if paragraph.include?("data-nosnippet")
        text = CGI.unescapeHTML(paragraph.gsub(/<[^>]*>/, "")).gsub(/\s+/, " ").strip
        next if text.length < 20 || text.match?(%r{\Ahttps?://\S+\z})
        next if text.start_with?("The original text is in Korean,", "原文は韓国語であり、")

        return text if text.length <= 160
        return text[0, 157].sub(/\s+[a-zA-Z]+\z/, "").rstrip + "…"
      end
      nil
    end

    def breadcrumbs(page, canonical)
      parent = @pages_by_url.fetch(page.data.fetch("parent_permalink"))
      pages = [
        ["prismawelt", absolute("/#{page.data.fetch('lang')}/")],
        [parent.data.fetch("title"), absolute(parent.url)],
        [page.data.fetch("title"), canonical]
      ]
      {
        "@type" => "BreadcrumbList", "@id" => canonical + "#breadcrumbs",
        "itemListElement" => pages.map.with_index(1) do |(name, url), position|
          { "@type" => "ListItem", "position" => position, "name" => name, "item" => url }
        end
      }
    end

    def decorate(page)
      language = page.data.fetch("lang")
      canonical_path = page.data["redirect_to"] || page.url
      canonical = absolute(canonical_path)
      description = page.data["description"] || @descriptions[canonical_path] || page.data["intro"]
      if page.data["article"]
        markdown = Kramdown::Document.new(page.content, input: "GFM")
        description ||= article_excerpt(markdown)
        images = article_images(markdown)
        page.data["sitemap_images"] = images.map { |attrs| absolute(attrs.fetch("src")) }
        cover = images.find { |attrs| attrs["src"] == page.data["cover_image"] } || images.first
      end
      description ||= @site.config.fetch("descriptions").fetch(language)
      headline = page.data["title"]
      home = page.data["layout"] == "home"
      default_title = home || headline == "HOME" ? "Iheon Kim (김이헌)" : headline
      tab_title = "#{default_title} — prismawelt"
      seo_title = page.data["search_title"] || tab_title
      modified = last_modified(page)
      page.data.merge!(
        "canonical_url" => canonical,
        "tab_title" => tab_title,
        "seo_title" => seo_title,
        "seo_description" => description,
        "seo_locale" => { "ko" => "ko_KR", "en" => "en_US", "ja" => "ja_JP" }.fetch(language),
        "seo_image" => cover && absolute(cover.fetch("src")),
        "seo_image_alt" => cover && cover["alt"],
        "last_modified_at" => modified
      )

      person = {
        "@type" => "Person", "@id" => absolute("/#author"),
        "name" => "Iheon Kim", "alternateName" => ["김이헌", "金 利憲", "キム・イホン", "prismawelt"],
        "url" => absolute("/ko/"),
        "affiliation" => { "@type" => "CollegeOrUniversity", "name" => "POSTECH" },
        "sameAs" => ["https://github.com/prismawelt", "https://blog.naver.com/prismawelt"]
      }
      website = {
        "@type" => "WebSite", "@id" => absolute("/#website"),
        "name" => "prismawelt", "alternateName" => "Iheon Kim",
        "url" => absolute("/"), "inLanguage" => ["ko", "en", "ja"],
        "author" => { "@id" => person["@id"] }
      }
      webpage = {
        "@type" => home ? "ProfilePage" : (page.data["layout"] == "archive" ? "CollectionPage" : "WebPage"),
        "@id" => canonical + "#webpage", "url" => canonical,
        "name" => seo_title, "description" => description, "inLanguage" => language,
        "isPartOf" => { "@id" => website["@id"] }
      }
      webpage["dateModified"] = modified if modified
      webpage["mainEntity"] = { "@id" => person["@id"] } if home
      if page.data["layout"] == "archive"
        members = @articles.fetch([language, page.data["collection_name"]], [])
        items = members.sort_by { |member| member.data["date"].to_s }.reverse
        webpage["mainEntity"] = {
          "@type" => "ItemList", "numberOfItems" => items.size,
          "itemListElement" => items.map.with_index(1) do |member, position|
            { "@type" => "ListItem", "position" => position, "name" => member.data["title"],
              "url" => absolute(member.url), "item" => { "@id" => absolute(member.url) + "#article" } }
          end
        }
      end
      graph = [person, website, webpage]

      if page.data["article"]
        article_type = page.data["section"] == "physics" ? "Article" : "BlogPosting"
        article = {
          "@type" => article_type, "@id" => canonical + "#article",
          "headline" => headline, "description" => description, "url" => canonical,
          "inLanguage" => language, "isAccessibleForFree" => true,
          "author" => { "@id" => person["@id"] },
          "mainEntityOfPage" => { "@id" => webpage["@id"] },
          "articleSection" => page.data["series"]
        }
        article["datePublished"] = page.data["date"].to_s[0, 10] if page.data["date"]
        article["dateModified"] = modified if modified
        article["image"] = [page.data["seo_image"]] if cover
        trail = breadcrumbs(page, canonical)
        webpage["breadcrumb"] = { "@id" => trail["@id"] }
        graph << trail
        original = absolute(page.data.fetch("lang_ko"))
        if language == "ko"
          article["workTranslation"] = %w[en ja].map do |lang|
            { "@type" => article_type, "@id" => absolute(page.data.fetch("lang_#{lang}")) + "#article",
              "url" => absolute(page.data.fetch("lang_#{lang}")), "inLanguage" => lang }
          end
        else
          article["translationOfWork"] = {
            "@type" => article_type, "@id" => original + "#article", "url" => original, "inLanguage" => "ko"
          }
        end
        webpage["mainEntity"] = { "@id" => article["@id"] }
        publication = @site.data.fetch("publications", {})[page.data["lang_ko"]]
        if publication
          page.data["publication"] = publication
          pdf = absolute(publication.fetch("pdf"))
          article["about"] = { "@id" => pdf }
          graph << {
            "@type" => "Thesis", "@id" => pdf, "url" => pdf, "name" => publication.fetch("title"),
            "author" => { "@id" => person["@id"] }, "datePublished" => publication.fetch("date"),
            "inLanguage" => publication.fetch("language"), "encodingFormat" => "application/pdf"
          }
        end
        graph << article
      end
      page.data["structured_data"] = JSON.generate({ "@context" => "https://schema.org", "@graph" => graph })
                                            .gsub("<", '\\u003c')
    end
  end
end

Liquid::Template.register_filter(Prismawelt::HeadingLinks)
