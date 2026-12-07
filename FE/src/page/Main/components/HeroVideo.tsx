import { useEffect, useRef, useState } from "react";
import style from "./HeroVideo.module.css";

type HeroVideoProps = {
  source?: string;
  startThreshold?: number;
};

export default function HeroVideo({
  source = "videos/hero.mp4",
  startThreshold = 0,
}: HeroVideoProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = true;
    const syncPlayback = () => {
      if (reducedMotion.matches || !visible || document.hidden) {
        video.pause();
      } else {
        void video.play().catch(() => {});
      }
    };
    const observer = window.IntersectionObserver
      ? new IntersectionObserver(([entry]) => {
          visible = entry.isIntersecting;
          syncPlayback();
        }, { threshold: startThreshold })
      : null;

    observer?.observe(video);
    reducedMotion.addEventListener("change", syncPlayback);
    document.addEventListener("visibilitychange", syncPlayback);
    syncPlayback();

    return () => {
      observer?.disconnect();
      reducedMotion.removeEventListener("change", syncPlayback);
      document.removeEventListener("visibilitychange", syncPlayback);
      video.pause();
    };
  }, [startThreshold]);

  return (
    <div className={style.heroMedia} aria-hidden="true">
      <video
        ref={videoRef}
        className={style.heroVideo}
        data-ready={ready}
        src={`${import.meta.env.BASE_URL}${source}`}
        autoPlay
        muted
        loop
        playsInline
        preload="metadata"
        disablePictureInPicture
        tabIndex={-1}
        onLoadedData={() => setReady(true)}
        onError={() => setReady(false)}
      />
      <div className={style.heroVideoOverlay} />
    </div>
  );
}
