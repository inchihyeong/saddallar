import { useEffect, useRef } from "react";
import { ChartPie, ChevronRight, CircleUserRound, Landmark, LogOut, Pencil, ReceiptText, RotateCcw, ShieldCheck, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import AppBar from "../../../mobile/components/AppBar/AppBar";
import NotificationBell from "../../../components/Notifications/NotificationBell";
import Carousel from "../../../mobile/components/Carousel/Carousel";
import { useToast } from "../../../mobile/components/Toast/ToastContext";
import useMyPage from "../hook/useMyPage";
import MyPageInfoSheet from "./MyPageInfoSheet";
import PortfolioSheet from "./PortfolioSheet";
import ProfileEditSheet from "./ProfileEditSheet";
import PortfolioDonut from "../components/PortfolioDonut";
import { toPortfolioSlices } from "../components/portfolioSlices";
import style from "../css/MyPage.mobile.module.css";

const signedRate = (rate: number) => `${rate > 0 ? "+" : ""}${rate.toFixed(2)}%`;

export default function MyPageMobile() {
  const {
    profile, isProfileLoading, profileError, retryProfile, applyProfile,
    account, accountStatus, accountError, balance, positions, isBalanceLoading, balanceError, retryAccount,
    recentOrders, isOrdersLoading, ordersError, recentOrderDays,
    dialog, setDialog, logout, isLoggingOut, withdraw, isWithdrawing, withdrawError,
  } = useMyPage();
  const { showToast } = useToast();

  // 불러오기 실패는 카드 안에 눌러 붙이지 않고 토스트로 알린다 — 화면을 밀어내지 않는다.
  const notified = useRef("");
  useEffect(() => {
    const message = profileError || accountError || balanceError;
    if (!message || notified.current === message) return;
    notified.current = message;
    showToast(message, {
      tone: "error",
      action: { label: "다시 시도", onPress: profileError ? retryProfile : retryAccount },
    });
  }, [profileError, accountError, balanceError, retryProfile, retryAccount, showToast]);

  return (
    <div className={style.page}>
      <AppBar title="내 정보" trailing={<NotificationBell inline />} />

      <main className={style.content}>
        <section className={style.profile} aria-label="프로필" aria-busy={isProfileLoading}>
          {profile.profileImg ? (
            <img className={style.avatar} src={profile.profileImg} alt="" referrerPolicy="no-referrer" />
          ) : (
            <CircleUserRound className={style.avatarFallback} size={62} strokeWidth={1} aria-hidden="true" />
          )}
          <div className={style.profileCopy}>
            <h2>{profile.name || "내 계정"}</h2>
            <p>{profile.email || (isProfileLoading ? "불러오는 중…" : "로그인한 계정 정보")}</p>
          </div>
          <button
            type="button"
            className={style.editButton}
            aria-label="프로필 수정"
            onClick={() => setDialog("profile")}
          >
            <Pencil size={17} />
          </button>
        </section>

        {/*
          카드를 세로로 쌓으면 자산 숫자를 보려고 스크롤부터 해야 한다.
          가로 캐러셀로 두면 첫 화면에서 바로 보이고, 옆 카드가 살짝 보여 더 있다는 것도 전달된다.
        */}
        <Carousel label="계좌와 연동 정보">
          <section className={style.card} aria-labelledby="m-account-heading">
            <div className={style.cardHeader}>
              <h2 id="m-account-heading">연결된 계좌</h2>
              <span className={style.cardIcon}><Landmark size={19} strokeWidth={1.6} /></span>
            </div>

            {accountStatus === "loading" && <p className={style.cardState}>계좌 정보를 불러오는 중…</p>}

            {accountStatus === "error" && (
              <div className={style.cardState}>
                <p>계좌 정보를 불러오지 못했어요.</p>
                <button type="button" className={style.retryButton} onClick={retryAccount}>
                  <RotateCcw size={13} aria-hidden="true" />다시 시도
                </button>
              </div>
            )}

            {accountStatus === "disconnected" && (
              <div className={style.cardState}>
                <p>아직 연결된 계좌가 없어요.</p>
                <Link className={style.cardCta} to="/company">계좌 연결하기<ChevronRight size={16} /></Link>
              </div>
            )}

            {accountStatus === "connected" && account && (
              <>
                <div className={style.accountTitle}>
                  <strong>{account.ibName}</strong>
                  <span className={style.badge}>
                    {account.tradingEnvironment === "demo" ? "모의투자" : "연결됨"}
                  </span>
                </div>
                <p className={style.accountNumber}>{account.maskedAccountNumber}</p>

                {balance ? (
                  <dl className={style.assets}>
                    <div>
                      <dt>보유 자산</dt>
                      <dd>{balance.totalAsset.toLocaleString("ko-KR")}<small>원</small></dd>
                    </div>
                    <div>
                      <dt>총 수익률</dt>
                      <dd className={balance.totalProfitLossRate < 0 ? style.negative : style.positive}>
                        {signedRate(balance.totalProfitLossRate)}
                      </dd>
                    </div>
                  </dl>
                ) : (
                  <p className={style.cardState}>
                    {isBalanceLoading ? "자산 정보를 불러오는 중…" : "자산 정보를 불러오지 못했어요."}
                  </p>
                )}

                <button type="button" className={style.cardCta} onClick={() => setDialog("broker")}>
                  증권사 변경<ChevronRight size={16} />
                </button>
              </>
            )}
          </section>

          <section className={style.card} aria-labelledby="m-portfolio-heading">
            <div className={style.cardHeader}>
              <h2 id="m-portfolio-heading">포트폴리오</h2>
              <span className={style.cardIcon}><ChartPie size={18} strokeWidth={1.6} /></span>
            </div>

            {balance ? (
              <>
                {/* 카드에서는 비율만 전한다. 조각 라벨은 이 크기에서 겹치므로 끈다. */}
                <div className={style.portfolioPreview}>
                  <PortfolioDonut
                    slices={toPortfolioSlices(balance, positions)}
                    centerValue={`${balance.totalQty}주`}
                    centerLabel="Total"
                    size={96}
                    showLabels={false}
                  />
                  <dl className={style.portfolioFacts}>
                    <div><dt>보유 종목</dt><dd>{balance.positionCount}개</dd></div>
                    <div><dt>현금 비중</dt><dd>{balance.cashRatio.toFixed(1)}%</dd></div>
                  </dl>
                </div>
              </>
            ) : (
              <p className={style.cardState}>
                {accountStatus === "connected"
                  ? isBalanceLoading ? "불러오는 중…" : "표시할 보유 내역이 없어요."
                  : "계좌를 연결하면 포트폴리오가 보여요."}
              </p>
            )}

            <button
              type="button"
              className={style.cardCta}
              disabled={!balance}
              onClick={() => setDialog("portfolio")}
            >
              포트폴리오 보기<ChevronRight size={16} />
            </button>
          </section>

          <section className={style.card} aria-labelledby="m-orders-heading">
            <div className={style.cardHeader}>
              <h2 id="m-orders-heading">매매 내역</h2>
              <span className={style.cardIcon}><ReceiptText size={18} strokeWidth={1.6} /></span>
            </div>

            {/* 계좌가 없으면 부를 내역 자체가 없다. 포트폴리오와 같은 말로 안내한다. */}
            {accountStatus === "disconnected" ? (
              <p className={style.cardState}>계좌를 연결하면 매매 내역이 보여요.</p>
            ) : isOrdersLoading ? (
              <p className={style.cardState}>불러오는 중…</p>
            ) : ordersError ? (
              <p className={style.cardState}>{ordersError}</p>
            ) : recentOrders.length === 0 ? (
              <p className={style.cardState}>최근 {recentOrderDays}일 동안 주문한 내역이 없어요.</p>
            ) : (
              <>
                <div className={style.orderCount}>
                  <strong>{recentOrders.length}건</strong>
                  <span>최근 {recentOrderDays}일</span>
                </div>
                {/* 목록 전체는 /orders 가 보여 준다. 여기서는 가장 최근 한 건만. */}
                <p className={style.orderLatest}>
                  <span className={style.orderName}>{recentOrders[0].name}</span>
                  <span>
                    {recentOrders[0].side === "BUY" ? "매수" : "매도"} ·{" "}
                    {recentOrders[0].orderQty.toLocaleString("ko-KR")}주
                  </span>
                </p>
              </>
            )}

            {accountStatus !== "disconnected" ? (
              <Link className={style.cardCta} to="/orders">
                매매 내역 보기<ChevronRight size={16} />
              </Link>
            ) : (
              <button type="button" className={style.cardCta} disabled>
                매매 내역 보기<ChevronRight size={16} />
              </button>
            )}
          </section>
        </Carousel>

        <section className={style.settingsSection} aria-labelledby="m-settings-heading">
          <h2 id="m-settings-heading">계정 관리</h2>
          <nav className={style.settings} aria-label="계정 설정">
            <button type="button" onClick={() => setDialog("security")}>
              <ShieldCheck size={19} /><span>계정 보안</span><ChevronRight size={17} />
            </button>
            <button type="button" onClick={() => setDialog("logout")} disabled={isLoggingOut}>
              <LogOut size={19} /><span>{isLoggingOut ? "로그아웃 중…" : "로그아웃"}</span><ChevronRight size={17} />
            </button>
            <button type="button" className={style.danger} onClick={() => setDialog("withdraw")}>
              <Trash2 size={19} /><span>회원 탈퇴</span><ChevronRight size={17} />
            </button>
          </nav>
        </section>

        <p className={style.footerNote}>
          증권사 변경 또는 회원 탈퇴 시 기존 연동 정보가 삭제됩니다.
          App Key·App Secret 표시는 화면 구성을 위한 예시입니다.
        </p>
      </main>

      {dialog === "portfolio" && balance && (
        <PortfolioSheet summary={balance} positions={positions} onClose={() => setDialog(null)} />
      )}
      {dialog === "profile" && (
        <ProfileEditSheet
          initial={{ name: profile.name, profileImg: profile.profileImg }}
          onUpdated={applyProfile}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog && dialog !== "profile" && dialog !== "portfolio" && (
        <MyPageInfoSheet
          kind={dialog}
          onClose={() => setDialog(null)}
          onLogout={logout}
          isLoggingOut={isLoggingOut}
          onWithdraw={withdraw}
          isWithdrawing={isWithdrawing}
          withdrawError={withdrawError}
        />
      )}
    </div>
  );
}
